
import json
import urllib.request

from murel.review.validation import validate_review
from murel.review.diff import validate_review_targets


from murel.integrations.github_api import ACCEPT, API_BASE, API_VERSION


def build_review_payload(review, files, commit_id):
    validate_review(review)
    validate_review_targets(review, files)

    comments = []

    for finding in review["findings"]:
        body = (
            f"**[{finding['severity']}]**\n\n"
            f"{finding['body']}"
        )

        suggestion = finding["suggestion"]

        if suggestion is not None:
            body += (
                "\n\n```suggestion\n"
                + suggestion.rstrip("\n")
                + "\n```"
            )

        comments.append({
            "path": finding["path"],
            "line": finding["line"],
            "side": "RIGHT",
            "body": body,
        })

    return {
        "commit_id": commit_id,
        "event": "COMMENT",
        "body": review["summary"],
        "comments": comments,
    }


def publish_review(repository, pr_number, token, payload):
    return github_post(f"/repos/{repository}/pulls/{pr_number}/reviews", token, payload)


def github_post(path, token, payload):
    request = urllib.request.Request(
        API_BASE + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": ACCEPT,
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": API_VERSION,
        },
        method="POST",
    )

    with urllib.request.urlopen(
        request, timeout=30
    ) as response:
        return json.load(response)
