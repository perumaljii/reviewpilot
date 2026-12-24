
import logging
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select

from app.database.session import SessionLocal
from app.models.github_installation import GitHubInstallation
from app.models.pull_request import PullRequest
from app.models.repository import Repository
from app.models.webhook_event import WebhookEvent
from app.workers.celery_app import celery_app


logger = logging.getLogger(__name__)


# Actions that should update pull request information in our database
PR_SYNC_ACTIONS: set[str] = {
    "opened",
    "synchronize",
    "reopened",
    "edited",
    "closed",
    "ready_for_review",
    "converted_to_draft",
}


# Actions that should eventually trigger an AI code review
PR_REVIEW_ACTIONS: set[str] = {
    "opened",
    "synchronize",
    "reopened",
    "ready_for_review",
}


def parse_github_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None

    return datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )


@celery_app.task(name="reviewpilot.webhook.process")
def process_webhook(event_id: str) -> None:
    db = SessionLocal()

    try:
        # Convert event ID string into UUID
        webhook_event_id: UUID = UUID(event_id)

        # Retrieve webhook event from PostgreSQL
        webhook_event = db.get(WebhookEvent, webhook_event_id)

        if webhook_event is None:
            logger.warning("Webhook event not found: %s", event_id)
            return

        # Avoid processing an already completed event
        if webhook_event.status == "processed":
            logger.info("Webhook event already processed: %s", event_id)
            return

        # Mark event as processing
        webhook_event.status = "processing"
        webhook_event.error_message = None
        webhook_event.processed_at = None

        db.commit()

        try:
            event_name: str = webhook_event.event_name
            action: str | None = webhook_event.action

            logger.info(
                "Processing GitHub event: %s, action: %s",
                event_name,
                action,
            )

            if (
                event_name == "pull_request"
                and action in PR_SYNC_ACTIONS
            ):
                # Extract installation and repository information
                installation_data = webhook_event.payload.get("installation")
                repository_data = webhook_event.payload.get("repository")
                pr_data = webhook_event.payload.get("pull_request")

                if not isinstance(installation_data, dict):
                    raise ValueError("Installation information missing")

                if not isinstance(repository_data, dict):
                    raise ValueError("Repository information missing")

                if not isinstance(pr_data, dict):
                    raise ValueError("Pull request information missing")

                github_installation_id = installation_data.get("id")
                github_repo_id = repository_data.get("id")
                github_pr_id = pr_data.get("id")

                if (
                    github_installation_id is None
                    or github_repo_id is None
                    or github_pr_id is None
                ):
                    raise ValueError(
                        "GitHub installation, repository or PR ID missing"
                    )

                # Find ReviewPilot installation
                installation = db.scalar(
                    select(GitHubInstallation).where(
                        GitHubInstallation.installation_id
                        == github_installation_id,
                        GitHubInstallation.is_active.is_(True),
                    )
                )

                if installation is None:
                    raise ValueError(
                        f"Active installation not found: "
                        f"{github_installation_id}"
                    )

                # Find repository belonging to this installation
                repository = db.scalar(
                    select(Repository).where(
                        Repository.github_repo_id == github_repo_id,
                        Repository.installation_id == installation.id,
                        Repository.is_active.is_(True),
                    )
                )

                if repository is None:
                    raise ValueError(
                        f"Active repository not found: {github_repo_id}"
                    )

                logger.info("Repository found: %s", repository.id)

                # Extract PR information
                pr_number = pr_data.get("number")
                head_data = pr_data.get("head")
                base_data = pr_data.get("base")
                user_data = pr_data.get("user")

                if (
                    pr_number is None
                    or not isinstance(head_data, dict)
                    or not isinstance(base_data, dict)
                    or not isinstance(user_data, dict)
                ):
                    raise ValueError(
                        "Required pull request information is missing"
                    )

                # Find existing pull request
                pull_request = db.scalar(
                    select(PullRequest).where(
                        PullRequest.repository_id == repository.id,
                        PullRequest.github_pr_id == github_pr_id,
                    )
                )

                is_new: bool = pull_request is None

                if is_new:
                    pull_request = PullRequest(
                        repository_id=repository.id,
                        github_pr_id=github_pr_id,
                        pr_number=pr_number,
                        title=pr_data["title"],
                        body=pr_data.get("body"),
                        state=pr_data["state"],
                        is_draft=pr_data["draft"],
                        author_login=user_data["login"],
                        head_branch=head_data["ref"],
                        base_branch=base_data["ref"],
                        head_sha=head_data["sha"],
                        base_sha=base_data["sha"],
                        html_url=pr_data["html_url"],
                        github_created_at=parse_github_datetime(
                            pr_data.get("created_at")
                        ),
                        github_updated_at=parse_github_datetime(
                            pr_data.get("updated_at")
                        ),
                        closed_at=parse_github_datetime(
                            pr_data.get("closed_at")
                        ),
                        merged_at=parse_github_datetime(
                            pr_data.get("merged_at")
                        ),
                    )

                    db.add(pull_request)

                else:
                    # Update existing pull request
                    pull_request.pr_number = pr_number
                    pull_request.title = pr_data["title"]
                    pull_request.body = pr_data.get("body")
                    pull_request.state = pr_data["state"]
                    pull_request.is_draft = pr_data["draft"]
                    pull_request.author_login = user_data["login"]
                    pull_request.head_branch = head_data["ref"]
                    pull_request.base_branch = base_data["ref"]
                    pull_request.head_sha = head_data["sha"]
                    pull_request.base_sha = base_data["sha"]
                    pull_request.html_url = pr_data["html_url"]
                    pull_request.github_created_at = parse_github_datetime(
                        pr_data.get("created_at")
                    )
                    pull_request.github_updated_at = parse_github_datetime(
                        pr_data.get("updated_at")
                    )
                    pull_request.closed_at = parse_github_datetime(
                        pr_data.get("closed_at")
                    )
                    pull_request.merged_at = parse_github_datetime(
                        pr_data.get("merged_at")
                    )

                db.flush()

                logger.info(
                    "Pull request %s: #%s - %s",
                    "created" if is_new else "updated",
                    pr_number,
                    pr_data["title"],
                )

                # Check whether this event should trigger an AI review
                should_trigger_review: bool = (
                    action in PR_REVIEW_ACTIONS
                    and not pull_request.is_draft
                )

                if should_trigger_review:
                    logger.info(
                        "Pull request is eligible for AI review: #%s",
                        pr_number,
                    )
                else:
                    logger.info(
                        "AI review skipped for pull request: #%s",
                        pr_number,
                    )

            elif event_name == "pull_request":
                logger.info(
                    "Ignoring unsupported pull request action: %s",
                    action,
                )

            else:
                logger.info("Event type received: %s", event_name)

            # Mark webhook event as successfully processed
            webhook_event.status = "processed"
            webhook_event.processed_at = datetime.now(timezone.utc)

            db.commit()

            logger.info(
                "Webhook event processed successfully: %s",
                event_id,
            )

        except Exception as exc:
            db.rollback()

            failed_event = db.get(
                WebhookEvent,
                webhook_event_id,
            )

            if failed_event is not None:
                failed_event.status = "failed"
                failed_event.error_message = str(exc)[:5000]
                db.commit()

            logger.exception(
                "Webhook event processing failed: %s",
                event_id,
            )

            raise

    finally:
        db.close()
