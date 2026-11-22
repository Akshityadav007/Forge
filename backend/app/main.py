from contextlib import asynccontextmanager
from pathlib import Path
from datetime import datetime, timedelta, timezone
import asyncio
import base64
import hashlib
import hmac
import os
import secrets
import subprocess
from uuid import uuid4
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.config import settings
from app.db import get_db
from app.git import initialize_repo, list_tree, repo_path, run_git, validate_revision
from app.models import AuditLog, PersonalAccessToken, PullRequest, PullRequestComment, PullRequestReview, Repository, User, now_utc
from app.schemas import Login, PasswordChange, ProfileUpdate, PullRequestCommentCreate, PullRequestCreate, PullRequestReviewCreate, RepoCreate, RepoOut, TokenCreate, UserCreate, UserOut
from app.rate_limit import LoginRateLimiter
from app.security import check_password, current_user, hash_password, issue_token, optional_user
from app import core_registry


login_limiter = LoginRateLimiter()


@asynccontextmanager
async def lifespan(_: FastAPI):
    Path(settings.forge_data_dir).mkdir(parents=True, exist_ok=True)
    registration = asyncio.create_task(core_registry.heartbeat())
    try:
        yield
    finally:
        core_registry.stop_heartbeat(registration)


app = FastAPI(title="Forge", version="0.1.0", description="Self-hosted developer platform", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["Authorization", "Content-Type"])


def user_view(user: User) -> dict:
    return {"id": user.id, "username": user.username, "email": user.email, "is_admin": user.is_admin}


def repo_view(repo: Repository) -> dict:
    return {"id": repo.id, "owner_id": repo.owner_id, "owner": repo.owner.username, "name": repo.name, "description": repo.description, "visibility": repo.visibility, "default_branch": repo.default_branch, "archived": repo.archived, "created_at": repo.created_at.isoformat()}


def can_read(repo: Repository, user: User | None) -> bool:
    return repo.visibility == "public" or (user is not None and (repo.owner_id == user.id or user.is_admin))


@app.get("/health/live")
def live():
    return {"status": "ok"}


@app.get("/health/ready")
def ready(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ready"}


@app.get("/api/v1/setup/status")
def setup_status(db: Session = Depends(get_db)):
    return {"setup_required": db.scalar(select(User.id).limit(1)) is None}


@app.post("/api/v1/setup")
def setup(payload: UserCreate, x_forge_setup_secret: str | None = Header(default=None), db: Session = Depends(get_db)):
    if x_forge_setup_secret is None or not hmac.compare_digest(x_forge_setup_secret, settings.forge_setup_secret.get_secret_value()):
        raise HTTPException(403, "Invalid setup secret")
    if db.scalar(select(User.id).limit(1)) is not None:
        raise HTTPException(409, "Initial setup is already complete")
    user = User(username=payload.username, email=payload.email, password_hash=hash_password(payload.password), is_admin=True)
    db.add(user)
    db.add(AuditLog(actor_id=None, action="instance.initialized", target=payload.username))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Username or email already exists") from exc
    db.refresh(user)
    return {"access_token": issue_token(user.id, user.auth_version), "token_type": "bearer", "user": user_view(user)}


@app.post("/api/v1/auth/register", status_code=201)
def register(payload: UserCreate, db: Session = Depends(get_db)):
    if not settings.forge_registration_enabled:
        raise HTTPException(403, "Public registration is disabled")
    user = User(username=payload.username, email=payload.email, password_hash=hash_password(payload.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Username or email already exists") from exc
    db.refresh(user)
    return {"access_token": issue_token(user.id, user.auth_version), "token_type": "bearer", "user": user_view(user)}


@app.post("/api/v1/auth/login")
def login(payload: Login, request: Request, db: Session = Depends(get_db)):
    client = request.client.host if request.client else "unknown"
    if login_limiter.is_limited(client):
        raise HTTPException(429, "Too many sign-in attempts. Try again in 15 minutes.", headers={"Retry-After": "900"})
    user = db.scalar(select(User).where(User.username == payload.username.lower()))
    if not user or not check_password(payload.password, user.password_hash):
        login_limiter.record_failure(client)
        raise HTTPException(401, "Invalid username or password")
    login_limiter.clear(client)
    return {"access_token": issue_token(user.id, user.auth_version), "token_type": "bearer", "user": user_view(user)}


@app.get("/api/v1/auth/tokens")
def list_tokens(user: User = Depends(current_user), db: Session = Depends(get_db)):
    tokens = db.scalars(select(PersonalAccessToken).where(PersonalAccessToken.user_id == user.id, PersonalAccessToken.revoked_at.is_(None)).order_by(PersonalAccessToken.created_at.desc())).all()
    return [{"id": item.id, "name": item.name, "prefix": item.token_prefix, "scopes": item.scopes.split(","), "created_at": item.created_at.isoformat(), "expires_at": item.expires_at.isoformat() if item.expires_at else None} for item in tokens]


@app.post("/api/v1/auth/tokens", status_code=201)
def create_token(payload: TokenCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    raw = "forge_pat_" + secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days) if payload.expires_in_days else None
    token = PersonalAccessToken(user_id=user.id, name=payload.name, token_hash=hashlib.sha256(raw.encode()).hexdigest(), token_prefix=raw[:20], scopes=",".join(payload.scopes), expires_at=expires_at)
    db.add(token)
    db.add(AuditLog(actor_id=user.id, action="token.created", target=payload.name))
    db.commit()
    return {"id": token.id, "name": token.name, "token": raw, "prefix": token.token_prefix, "scopes": token.scopes.split(","), "expires_at": token.expires_at.isoformat() if token.expires_at else None}


@app.delete("/api/v1/auth/tokens/{token_id}", status_code=204)
def revoke_token(token_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    token = db.scalar(select(PersonalAccessToken).where(PersonalAccessToken.id == token_id, PersonalAccessToken.user_id == user.id, PersonalAccessToken.revoked_at.is_(None)))
    if not token:
        raise HTTPException(404, "Token not found")
    token.revoked_at = now_utc()
    db.add(AuditLog(actor_id=user.id, action="token.revoked", target=token.name))
    db.commit()
    return Response(status_code=204)


@app.get("/api/v1/users/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@app.get("/api/v1/admin/users", response_model=list[UserOut])
def admin_list_users(admin: User = Depends(current_user), db: Session = Depends(get_db)):
    if not admin.is_admin:
        raise HTTPException(403, "Platform administrator access required")
    return db.scalars(select(User).order_by(User.created_at)).all()


@app.post("/api/v1/admin/users", status_code=201, response_model=UserOut)
def admin_create_user(payload: UserCreate, admin: User = Depends(current_user), db: Session = Depends(get_db)):
    if not admin.is_admin:
        raise HTTPException(403, "Platform administrator access required")
    user = User(username=payload.username, email=payload.email, password_hash=hash_password(payload.password), is_admin=False)
    db.add(user)
    db.add(AuditLog(actor_id=admin.id, action="admin.user_created", target=payload.username))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Username or email already exists") from exc
    db.refresh(user)
    return user


@app.delete("/api/v1/admin/users/{user_id}", status_code=204)
def admin_delete_user(user_id: int, admin: User = Depends(current_user), db: Session = Depends(get_db)):
    if not admin.is_admin:
        raise HTTPException(403, "Platform administrator access required")
    if user_id == admin.id:
        raise HTTPException(409, "The active administrator account cannot delete itself")
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    db.add(AuditLog(actor_id=admin.id, action="admin.user_deleted", target=user.username))
    db.delete(user)
    db.commit()
    return Response(status_code=204)


@app.patch("/api/v1/users/me/profile", response_model=UserOut)
def update_profile(payload: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.email = payload.email
    db.add(AuditLog(actor_id=user.id, action="user.profile_updated", target=user.username))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Email address is already in use") from exc
    db.refresh(user)
    return user


@app.patch("/api/v1/users/me/password", status_code=204)
def change_password(payload: PasswordChange, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not check_password(payload.current_password, user.password_hash):
        raise HTTPException(403, "Current password is incorrect")
    user.password_hash = hash_password(payload.new_password)
    user.auth_version += 1
    db.add(AuditLog(actor_id=user.id, action="user.password_changed", target=user.username))
    db.commit()
    return Response(status_code=204)


@app.get("/api/v1/repositories")
def repositories(db: Session = Depends(get_db)):
    # Public discovery is intentionally explicit; private repositories never appear here.
    items = db.scalars(select(Repository).where(Repository.visibility == "public").order_by(Repository.updated_at.desc()).limit(100)).all()
    return [repo_view(repo) for repo in items]


@app.get("/api/v1/users/me/repositories")
def my_repositories(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [repo_view(repo) for repo in db.scalars(select(Repository).where(Repository.owner_id == user.id).order_by(Repository.updated_at.desc())).all()]


@app.post("/api/v1/repositories", status_code=201)
def create_repository(payload: RepoCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = Repository(owner_id=user.id, name=payload.name, description=payload.description, visibility=payload.visibility, storage_key=uuid4().hex)
    db.add(repo)
    try:
        db.flush()
        initialize_repo(repo, payload.initialize_readme)
        db.add(AuditLog(actor_id=user.id, action="repository.created", target=f"{user.username}/{repo.name}"))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        import shutil
        shutil.rmtree(repo_path(repo), ignore_errors=True)
        raise HTTPException(409, "Repository already exists") from exc
    except Exception:
        db.rollback()
        import shutil
        shutil.rmtree(repo_path(repo), ignore_errors=True)
        raise
    db.refresh(repo)
    return repo_view(repo)


@app.delete("/api/v1/repos/{owner}/{name}", status_code=204)
def delete_repository(owner: str, name: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = get_repo(owner, name, db)
    if not can_write(repo, user):
        raise HTTPException(403, "Repository write access required")
    storage = repo_path(repo)
    tombstone = storage.with_name(f".delete-{uuid4().hex}.git")
    if storage.exists():
        storage.rename(tombstone)
    db.add(AuditLog(actor_id=user.id, action="repository.deleted", target=f"{owner}/{name}"))
    db.delete(repo)
    try:
        db.commit()
    except Exception:
        db.rollback()
        if tombstone.exists():
            tombstone.rename(storage)
        raise
    if tombstone.exists():
        import shutil
        shutil.rmtree(tombstone, ignore_errors=True)
    return Response(status_code=204)


def get_repo(owner: str, name: str, db: Session) -> Repository:
    repo = db.scalar(select(Repository).join(User).where(User.username == owner.lower(), Repository.name == name))
    if not repo:
        raise HTTPException(404, "Repository not found")
    return repo


def can_write(repo: Repository, user: User) -> bool:
    return repo.owner_id == user.id or user.is_admin


def pull_view(pull: PullRequest, repository: Repository, db: Session, include_activity: bool = False) -> dict:
    author = db.get(User, pull.author_id)
    result = {"id": pull.id, "number": pull.number, "title": pull.title, "description": pull.description, "source_branch": pull.source_branch, "target_branch": pull.target_branch, "state": pull.state, "author_id": pull.author_id, "author": author.username if author else "unknown", "repository": f"{repository.owner.username}/{repository.name}", "merge_commit_oid": pull.merge_commit_oid, "created_at": pull.created_at.isoformat(), "updated_at": pull.updated_at.isoformat(), "merged_at": pull.merged_at.isoformat() if pull.merged_at else None}
    if include_activity:
        comments = db.execute(select(PullRequestComment, User.username).join(User, User.id == PullRequestComment.author_id).where(PullRequestComment.pull_request_id == pull.id).order_by(PullRequestComment.created_at, PullRequestComment.id)).all()
        reviews = db.execute(select(PullRequestReview, User.username).join(User, User.id == PullRequestReview.reviewer_id).where(PullRequestReview.pull_request_id == pull.id).order_by(PullRequestReview.created_at, PullRequestReview.id)).all()
        result["comments"] = [{"id": c.id, "author": username, "body": c.body, "created_at": c.created_at.isoformat()} for c, username in comments]
        result["reviews"] = [{"id": r.id, "reviewer": username, "commit_oid": r.commit_oid, "state": r.state, "body": r.body, "created_at": r.created_at.isoformat()} for r, username in reviews]
    return result


def pull_branch_oid(repo: Repository, branch: str) -> str:
    branches = {line for line in run_git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines() if line}
    if branch not in branches:
        raise HTTPException(422, f"Branch does not exist: {branch}")
    return run_git(repo, "rev-parse", "--verify", f"refs/heads/{branch}").strip()


def get_pull(repo: Repository, number: int, db: Session) -> PullRequest:
    pull = db.scalar(select(PullRequest).where(PullRequest.repository_id == repo.id, PullRequest.number == number))
    if not pull:
        raise HTTPException(404, "Pull request not found")
    return pull


@app.get("/api/v1/repos/{owner}/{name}")
def repository_detail(owner: str, name: str, db: Session = Depends(get_db), user: User | None = Depends(optional_user)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    return repo_view(repo)


@app.get("/api/v1/repos/{owner}/{name}/branches")
def branches(owner: str, name: str, db: Session = Depends(get_db), user: User | None = Depends(optional_user)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    raw = run_git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return {"branches": [x for x in raw.splitlines() if x]}


@app.get("/api/v1/repos/{owner}/{name}/commits")
def commits(owner: str, name: str, ref: str = Query(default="HEAD", max_length=255), limit: int = Query(default=30, ge=1, le=100), db: Session = Depends(get_db), user: User | None = Depends(optional_user)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    ref = validate_revision(ref)
    try:
        raw = run_git(repo, "log", "--date=iso-strict", "--format=%H%x00%an%x00%ae%x00%ad%x00%s", "-n", str(limit), ref)
    except HTTPException:
        try:
            run_git(repo, "rev-parse", "--verify", "HEAD")
        except HTTPException:
            return {"commits": []}
        raise
    result = []
    for line in raw.splitlines():
        parts = line.split("\0", 4)
        if len(parts) == 5:
            oid, author, email, committed_at, subject = parts
            result.append({"oid": oid, "short_oid": oid[:8], "author": author, "email": email, "committed_at": committed_at, "subject": subject})
    return {"commits": result}


@app.get("/api/v1/pulls")
def list_my_pull_requests(user: User = Depends(current_user), db: Session = Depends(get_db), state: str = Query(default="open", pattern="^(open|closed|merged|all)$")):
    query = select(PullRequest, Repository).join(Repository, Repository.id == PullRequest.repository_id).where(or_(Repository.owner_id == user.id, Repository.visibility == "public"))
    if state != "all":
        query = query.where(PullRequest.state == state)
    rows = db.execute(query.order_by(PullRequest.updated_at.desc()).limit(100)).all()
    return [pull_view(pull, repo, db) for pull, repo in rows]


@app.get("/api/v1/repos/{owner}/{name}/pulls")
def list_pull_requests(owner: str, name: str, state: str = Query(default="open", pattern="^(open|closed|merged|all)$"), db: Session = Depends(get_db), user: User | None = Depends(optional_user)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    query = select(PullRequest).where(PullRequest.repository_id == repo.id)
    if state != "all":
        query = query.where(PullRequest.state == state)
    return [pull_view(pull, repo, db) for pull in db.scalars(query.order_by(PullRequest.updated_at.desc()).limit(100)).all()]


@app.post("/api/v1/repos/{owner}/{name}/pulls", status_code=201)
def create_pull_request(owner: str, name: str, payload: PullRequestCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = get_repo(owner, name, db)
    if not can_write(repo, user):
        raise HTTPException(403, "Repository write access required")
    if payload.source_branch == payload.target_branch:
        raise HTTPException(422, "Source and target branches must differ")
    pull_branch_oid(repo, payload.source_branch)
    pull_branch_oid(repo, payload.target_branch)
    duplicate = db.scalar(select(PullRequest.id).where(PullRequest.repository_id == repo.id, PullRequest.source_branch == payload.source_branch, PullRequest.target_branch == payload.target_branch, PullRequest.state == "open"))
    if duplicate:
        raise HTTPException(409, "An open pull request already exists for these branches")
    number = int(db.scalar(select(func.max(PullRequest.number)).where(PullRequest.repository_id == repo.id)) or 0) + 1
    pull = PullRequest(repository_id=repo.id, number=number, author_id=user.id, title=payload.title.strip(), description=payload.description, source_branch=payload.source_branch, target_branch=payload.target_branch, state="open")
    db.add(pull)
    db.add(AuditLog(actor_id=user.id, action="pull_request.created", target=f"{owner}/{name}#{number}"))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Could not allocate a pull request number; retry") from exc
    db.refresh(pull)
    return pull_view(pull, repo, db)


@app.get("/api/v1/repos/{owner}/{name}/pulls/{number}")
def pull_request_detail(owner: str, name: str, number: int, db: Session = Depends(get_db), user: User | None = Depends(optional_user)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    return pull_view(get_pull(repo, number, db), repo, db, include_activity=True)


@app.get("/api/v1/repos/{owner}/{name}/pulls/{number}/diff")
def pull_request_diff(owner: str, name: str, number: int, db: Session = Depends(get_db), user: User | None = Depends(optional_user)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    pull = get_pull(repo, number, db)
    base_oid = pull_branch_oid(repo, pull.target_branch)
    head_oid = pull_branch_oid(repo, pull.source_branch)
    diff = run_git(repo, "diff", "--no-ext-diff", "--no-color", "--unified=3", base_oid, head_oid, timeout=30)
    if len(diff) > 1_000_000:
        diff = diff[:1_000_000] + "\n\n[Diff truncated at 1 MB]"
    return {"diff": diff, "base_oid": base_oid, "head_oid": head_oid}


@app.post("/api/v1/repos/{owner}/{name}/pulls/{number}/comments", status_code=201)
def comment_on_pull_request(owner: str, name: str, number: int, payload: PullRequestCommentCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    pull = get_pull(repo, number, db)
    comment = PullRequestComment(pull_request_id=pull.id, author_id=user.id, body=payload.body)
    db.add(comment)
    db.add(AuditLog(actor_id=user.id, action="pull_request.commented", target=f"{owner}/{name}#{number}"))
    db.commit()
    return {"id": comment.id, "author": user.username, "body": comment.body, "created_at": comment.created_at.isoformat()}


@app.post("/api/v1/repos/{owner}/{name}/pulls/{number}/reviews", status_code=201)
def review_pull_request(owner: str, name: str, number: int, payload: PullRequestReviewCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    pull = get_pull(repo, number, db)
    if pull.state != "open":
        raise HTTPException(409, "Only open pull requests can be reviewed")
    if pull.author_id == user.id:
        raise HTTPException(403, "You cannot submit a review on your own pull request")
    commit_oid = pull_branch_oid(repo, pull.source_branch)
    review = PullRequestReview(pull_request_id=pull.id, reviewer_id=user.id, commit_oid=commit_oid, state=payload.state, body=payload.body)
    db.add(review)
    db.add(AuditLog(actor_id=user.id, action="pull_request.reviewed", target=f"{owner}/{name}#{number}"))
    db.commit()
    return {"id": review.id, "reviewer": user.username, "commit_oid": review.commit_oid, "state": review.state, "body": review.body, "created_at": review.created_at.isoformat()}


@app.post("/api/v1/repos/{owner}/{name}/pulls/{number}/merge")
def merge_pull_request(owner: str, name: str, number: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = get_repo(owner, name, db)
    if not can_write(repo, user):
        raise HTTPException(403, "Repository write access required")
    pull = get_pull(repo, number, db)
    if pull.state != "open":
        raise HTTPException(409, "Pull request is not open")
    base_oid = pull_branch_oid(repo, pull.target_branch)
    head_oid = pull_branch_oid(repo, pull.source_branch)
    latest_reviews = db.scalars(select(PullRequestReview).where(PullRequestReview.pull_request_id == pull.id, PullRequestReview.commit_oid == head_oid).order_by(PullRequestReview.created_at, PullRequestReview.id)).all()
    latest_by_reviewer = {review.reviewer_id: review for review in latest_reviews}
    if any(review.state == "changes_requested" for review in latest_by_reviewer.values()):
        raise HTTPException(409, "A reviewer has requested changes on the current source commit")
    try:
        tree_oid = run_git(repo, "merge-tree", "--write-tree", base_oid, head_oid, timeout=30).splitlines()[0].strip()
    except (HTTPException, IndexError) as exc:
        raise HTTPException(409, "Pull request has merge conflicts") from exc
    env = {**os.environ, "GIT_AUTHOR_NAME": user.username, "GIT_AUTHOR_EMAIL": user.email, "GIT_COMMITTER_NAME": user.username, "GIT_COMMITTER_EMAIL": user.email}
    message = f"Merge pull request #{pull.number}: {pull.title}"
    try:
        merge_oid = subprocess.run(["git", "--git-dir", str(repo_path(repo)), "commit-tree", tree_oid, "-p", base_oid, "-p", head_oid, "-m", message], check=True, capture_output=True, text=True, timeout=20, env=env).stdout.strip()
        run_git(repo, "update-ref", f"refs/heads/{pull.target_branch}", merge_oid, base_oid)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, HTTPException) as exc:
        raise HTTPException(409, "The target branch changed during merge; refresh and try again") from exc
    pull.state = "merged"
    pull.merge_commit_oid = merge_oid
    pull.merged_at = now_utc()
    db.add(AuditLog(actor_id=user.id, action="pull_request.merged", target=f"{owner}/{name}#{number}"))
    db.commit()
    return pull_view(pull, repo, db)


@app.post("/api/v1/repos/{owner}/{name}/pulls/{number}/close")
def close_pull_request(owner: str, name: str, number: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    repo = get_repo(owner, name, db)
    pull = get_pull(repo, number, db)
    if pull.author_id != user.id and not can_write(repo, user):
        raise HTTPException(403, "Only the author or a repository maintainer can close this pull request")
    if pull.state != "open":
        raise HTTPException(409, "Only open pull requests can be closed")
    pull.state = "closed"
    db.add(AuditLog(actor_id=user.id, action="pull_request.closed", target=f"{owner}/{name}#{number}"))
    db.commit()
    return pull_view(pull, repo, db)


@app.get("/api/v1/repos/{owner}/{name}/tree")
def tree(owner: str, name: str, ref: str = Query(default="HEAD", max_length=255), path: str = Query(default="", max_length=1000), db: Session = Depends(get_db), user: User | None = Depends(optional_user)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    return {"ref": ref, "path": path, "entries": list_tree(repo, ref, path)}


@app.get("/api/v1/repos/{owner}/{name}/raw")
def raw_file(owner: str, name: str, path: str = Query(min_length=1, max_length=1000), ref: str = Query(default="HEAD", max_length=255), db: Session = Depends(get_db), user: User | None = Depends(optional_user)):
    repo = get_repo(owner, name, db)
    if not can_read(repo, user):
        raise HTTPException(404, "Repository not found")
    if path.startswith("/") or "\\" in path or ".." in path.split("/") or ":" in path:
        raise HTTPException(400, "Invalid repository path")
    if not path or path.startswith("-") or any(part.startswith("-") for part in path.split("/")) or not all(part not in {"", ".", ".."} for part in path.split("/")):
        raise HTTPException(400, "Invalid repository path")
    ref = validate_revision(ref)
    try:
        content = run_git(repo, "show", f"{ref}:{path}")
    except HTTPException as exc:
        raise HTTPException(404, "File not found") from exc
    if len(content) > 1_000_000:
        raise HTTPException(413, "File is too large to display")
    return {"path": path, "content": content}


def git_pat(request: Request, db: Session) -> tuple[User, set[str]] | None:
    authorization = request.headers.get("authorization", "")
    scheme, _, encoded = authorization.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return None
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
        username, raw_token = decoded.split(":", 1)
    except (ValueError, UnicodeDecodeError):
        return None
    token = db.scalar(select(PersonalAccessToken).where(PersonalAccessToken.token_hash == hashlib.sha256(raw_token.encode()).hexdigest(), PersonalAccessToken.revoked_at.is_(None)))
    if not token:
        return None
    expiry = token.expires_at
    if expiry is not None:
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= datetime.now(timezone.utc):
            return None
    user = db.get(User, token.user_id)
    if not user or not hmac.compare_digest(user.username, username.lower()):
        return None
    return user, set(token.scopes.split(","))


@app.api_route("/git/{owner}/{name}.git/{git_path:path}", methods=["GET", "POST"], include_in_schema=False)
async def git_http(owner: str, name: str, git_path: str, request: Request, db: Session = Depends(get_db)):
    if ".." in git_path.split("/") or "\\" in git_path:
        raise HTTPException(400, "Invalid Git transport path")
    repo = get_repo(owner, name, db)
    auth = git_pat(request, db)
    is_write = git_path.endswith("git-receive-pack") or "service=git-receive-pack" in request.url.query
    scope = "repo:write" if is_write else "repo:read"
    if not can_read(repo, auth[0] if auth else None):
        raise HTTPException(404, "Repository not found")
    if is_write:
        if not auth:
            raise HTTPException(401, "A Forge personal access token is required", headers={"WWW-Authenticate": 'Basic realm="Forge Git"'})
        user, scopes = auth
        if scope not in scopes or not (repo.owner_id == user.id or user.is_admin):
            raise HTTPException(403, "Token or account does not have repository write access")
    elif auth and scope not in auth[1]:
        raise HTTPException(403, "Token does not have repository read access")
    elif repo.visibility != "public" and not auth:
        raise HTTPException(401, "A Forge personal access token is required", headers={"WWW-Authenticate": 'Basic realm="Forge Git"'})
    if request.method == "POST" and git_path not in {"git-upload-pack", "git-receive-pack"}:
        raise HTTPException(400, "Unsupported Git transport operation")
    body = await request.body()
    if len(body) > 50 * 1024 * 1024:
        raise HTTPException(413, "Git request is too large")
    root = (Path(settings.forge_data_dir).resolve() / "repositories").resolve()
    env = {
        **os.environ,
        "GIT_PROJECT_ROOT": str(root),
        "GIT_HTTP_EXPORT_ALL": "1",
        "PATH_INFO": f"/{repo.storage_key}.git/{git_path}",
        "QUERY_STRING": request.url.query,
        "REQUEST_METHOD": request.method,
        "GATEWAY_INTERFACE": "CGI/1.1",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "SERVER_NAME": request.url.hostname or "localhost",
        "SERVER_PORT": str(request.url.port or (443 if request.url.scheme == "https" else 80)),
        "REMOTE_ADDR": request.client.host if request.client else "127.0.0.1",
        "CONTENT_TYPE": request.headers.get("content-type", ""),
        "CONTENT_LENGTH": str(len(body)),
        "GIT_PROTOCOL": request.headers.get("git-protocol", ""),
        "HTTP_GIT_PROTOCOL": request.headers.get("git-protocol", ""),
    }
    if auth:
        env["REMOTE_USER"] = auth[0].username
    try:
        result = await asyncio.to_thread(subprocess.run, ["git", "http-backend"], input=body, capture_output=True, env=env, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, "Git transport timed out") from exc
    except FileNotFoundError as exc:
        raise HTTPException(503, "Native Git HTTP backend is unavailable") from exc
    if result.returncode != 0:
        raise HTTPException(502, "Git transport failed")
    output = result.stdout
    separator = b"\r\n\r\n" if b"\r\n\r\n" in output else b"\n\n"
    if separator not in output:
        raise HTTPException(502, "Invalid Git backend response")
    raw_headers, content = output.split(separator, 1)
    status = 200
    headers: dict[str, str] = {}
    for line in raw_headers.decode("latin-1").splitlines():
        key, _, value = line.partition(":")
        if key.lower() == "status":
            status = int(value.strip().split(" ", 1)[0])
        elif key and key.lower() not in {"connection", "transfer-encoding"}:
            headers[key] = value.strip()
    return Response(content=content, status_code=status, headers=headers)
