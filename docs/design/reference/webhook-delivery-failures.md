---
type: Reference
title: What GitHub and GitLab do after a failed webhook delivery
description: When a delivery counts as failed, that neither host sends it again on its own, and when GitLab switches the webhook off.
subject_version: "GitHub.com documentation as of 2026-12-31; GitLab 19.8.0-pre at 85d5eb1a"
valid_for: "GitHub.com and GitLab 19.x"
generated:
  by: process:researching-references
  at: 2026-12-31T09:43:33+00:00
stale_after: 2027-06-30T00:00:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-31T09:44:07+00:00
status: stable
sources:
  - id: gh-failed
    title: "GitHub: Handling failed webhook deliveries"
    resource: https://docs.github.com/en/webhooks/using-webhooks/handling-failed-webhook-deliveries
    accessed: 2026-12-31
  - id: gh-best
    title: "GitHub: Best practices for using webhooks"
    resource: https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks
    accessed: 2026-12-31
  - id: gh-redeliver
    title: "GitHub: Redelivering webhooks"
    resource: https://docs.github.com/en/webhooks/testing-and-troubleshooting-webhooks/redelivering-webhooks
    accessed: 2026-12-31
  - id: gh-trouble
    title: "GitHub: Troubleshooting webhooks"
    resource: https://docs.github.com/en/webhooks/testing-and-troubleshooting-webhooks/troubleshooting-webhooks
    accessed: 2026-12-31
  - id: gl-webhooks
    title: "GitLab: Webhooks"
    resource: https://gitlab.com/gitlab-org/gitlab/-/blob/85d5eb1afb29e7956e1616a53925184622217aeb/doc/user/project/integrations/webhooks.md
    accessed: 2026-12-31
  - id: gl-com
    title: "GitLab.com settings, Other limits"
    resource: https://gitlab.com/gitlab-org/gitlab/-/blob/85d5eb1afb29e7956e1616a53925184622217aeb/doc/user/gitlab_com/_index.md
    accessed: 2026-12-31
  - id: gl-config
    title: "GitLab, config/gitlab.yml.example"
    resource: https://gitlab.com/gitlab-org/gitlab/-/blob/85d5eb1afb29e7956e1616a53925184622217aeb/config/gitlab.yml.example
    accessed: 2026-12-31
  - id: gl-service
    title: "GitLab, app/services/web_hook_service.rb"
    resource: https://gitlab.com/gitlab-org/gitlab/-/blob/85d5eb1afb29e7956e1616a53925184622217aeb/app/services/web_hook_service.rb
    accessed: 2026-12-31
  - id: gl-worker
    title: "GitLab, app/workers/web_hook_worker.rb"
    resource: https://gitlab.com/gitlab-org/gitlab/-/blob/85d5eb1afb29e7956e1616a53925184622217aeb/app/workers/web_hook_worker.rb
    accessed: 2026-12-31
  - id: gl-disabling
    title: "GitLab, app/models/concerns/web_hooks/auto_disabling.rb"
    resource: https://gitlab.com/gitlab-org/gitlab/-/blob/85d5eb1afb29e7956e1616a53925184622217aeb/app/models/concerns/web_hooks/auto_disabling.rb
    accessed: 2026-12-31
  - id: gl-flag
    title: "GitLab, the auto_disabling_web_hooks feature flag"
    resource: https://gitlab.com/gitlab-org/gitlab/-/blob/85d5eb1afb29e7956e1616a53925184622217aeb/config/feature_flags/ops/auto_disabling_web_hooks.yml
    accessed: 2026-12-31
---

# What GitHub and GitLab do after a failed webhook delivery

## Scope

- Covers: what each host counts as a failed push-webhook delivery, whether it
  sends one again, how a person can, and when GitLab stops sending.
- Does not cover: signatures and tokens, the payload, GitHub Enterprise
  Server, or webhooks of GitHub Apps.
- Depended on by: `src/markdown_vault_mcp/_webhooks.py` (which status answers
  a delivery), `docs/use/git-integration.md` § Push-Triggered Pull: Webhooks.

## Claims

### GitHub

- A 4xx or 5xx answer is recorded as a failed delivery. [source: gh-trouble]
- GitHub.com waits 10 seconds for the answer, then ends the connection and
  records a failure. [source: gh-best]
  [pins: tests/test_webhooks.py::TestAPushReachesTheVault::test_the_host_has_its_answer_before_the_pull_starts]
- "GitHub does not automatically redeliver failed deliveries."
  [source: gh-failed]
- Someone with admin access to the repository can redeliver a delivery of the
  past three days, in the webhook's settings or through the REST API.
  [source: gh-redeliver]

### GitLab

- An answer that is neither a 2xx nor a 3xx counts as failed, and so do a
  timeout and other HTTP errors. [source: gl-service]
- GitLab waits 10 seconds by default. GitLab.com uses 10; a self-managed
  instance can change it. [source: gl-com] [source: gl-config]
- GitLab does not send a failed delivery again on its own. The worker has
  `retry: 4`, but that applies to a job that raises: an answer with an error
  status ends the job normally, and the service catches timeouts and
  connection errors. [source: gl-worker] [source: gl-service]
- The documentation calls `webhook-id` and `Idempotency-Key` "consistent across
  webhook retries". It does not say what a retry is; its other use of the word
  is a person's: "when you test or retry a webhook in the UI".
  [source: gl-webhooks]
- A Maintainer or Owner can select **Resend Request** on a delivery in
  **Recent events**, which holds the last two days. [source: gl-webhooks]
- A project or group webhook that fails four times in a row is temporarily
  disabled, first for one minute and on later failures for longer, up to 24
  hours. After 40 failures in a row it is disabled until a test request gets a
  2xx answer. [source: gl-webhooks] [source: gl-disabling]
- An event that happens while the webhook is disabled is not sent.
  [source: gl-service]
- One successful delivery sets the count back to zero. [source: gl-disabling]
- The switch-off sits behind the `auto_disabling_web_hooks` flag, which is off
  by default for self-managed instances. [source: gl-flag]

## Where this project departs from the subject

- Nowhere. Both hosts advise answering first and working afterwards
  [source: gh-best] [source: gl-webhooks], and since
  [#3238](https://github.com/pvliesdonk/markdown-vault-mcp/issues/3238) the
  handler does: `docs/design/design.md`, "A push is answered before it is acted
  on".

## Not covered

- No live webhook was driven to a failure or a switch-off on either host; an
  observation on GitLab.com would confirm the reading of its source.
- Whether GitHub ever disables a failing webhook. Its pages read here name no
  such measure.
