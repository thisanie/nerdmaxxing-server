# NerdMaxxing API Contract

## Overview

- **Base path:** `/api/v1`
- **Format:** JSON request and response bodies
- **Authentication:** Send an access token on protected endpoints:

  ```http
  Authorization: Bearer <access_token>
  ```

- **Timestamps:** ISO 8601 datetime strings in UTC.
- **IDs:** Strings.
- **File uploads:** Uploaded files are stored in the configured S3-compatible blob storage.
- **Validation failures:** FastAPI returns `422 Unprocessable Entity` with a `detail` array.
- **Rate limiting:** Google authentication, token refresh, and username availability are rate limited per client IP.

## Common Responses

Successful protected calls may return `401 Unauthorized` when the bearer token is missing, invalid, expired, or belongs to a revoked session.

Application errors use this shape:

```json
{
  "detail": "Human-readable explanation."
}
```

### Cloudflare R2 storage configuration

Uploads require these environment variables:

```text
R2_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
R2_BUCKET=your-bucket
R2_ACCESS_KEY_ID=your-r2-access-key-id
R2_SECRET_ACCESS_KEY=your-r2-secret
R2_REGION=auto
R2_PUBLIC_URL=https://images.example.com
```

Create an R2 API token with object read/write access to the bucket. Configure a public custom domain or `r2.dev` URL and set `R2_PUBLIC_URL` so profile image URLs remain readable after the upload response; without it, the API returns a one-hour presigned URL. Uploads are limited to 10 MB and support JPEG, JPG, PNG, WebP, AVIF, HEIC, HEIF, PDF, and plain text.

## Health

### `GET /`

Returns service availability.

```json
{
  "status": "ok"
}
```

## Authentication

### `POST /api/v1/auth/google`

Exchanges a Google ID token for an application access and refresh token. Rate limited to 10 requests per minute.

Request:

```json
{
  "id_token": "google-id-token"
}
```

Response `200 OK`:

```json
{
  "access_token": "jwt",
  "refresh_token": "opaque-refresh-token",
  "token_type": "bearer",
  "user_id": "user-id",
  "username": null,
  "needs_username": true,
  "needs_password": false,
  "is_new_user": true,
  "display_name": "Ada Lovelace",
  "avatar_url": "https://example.com/avatar.png"
}
```

Returns `401 Unauthorized` for an invalid Google token or an unverified Google email address.

After selecting a username, an authenticated user can set a password once:

### `POST /api/v1/auth/password/setup`

Requires a bearer token. Passwords must be 12-128 characters. The password is stored as an Argon2id hash and is never returned.

Request:

```json
{
  "password": "a-long-user-chosen-password"
}
```

Response: `204 No Content`.

Returns `409 Conflict` if the user has not selected a username or already has a password.

### `GET /api/v1/auth/password/status`

Requires a bearer token. Reports whether the authenticated user has set a password without returning password data.

Response `200 OK`:

```json
{
  "has_password": false
}
```

### `PATCH /api/v1/auth/password`

Requires a bearer token and the current password. New passwords must be 12-128 characters. Returns `204 No Content` when updated. If no password is set, use the setup endpoint instead.

Request:

```json
{
  "current_password": "current-user-password",
  "new_password": "a-new-long-user-chosen-password"
}
```

Returns `401 Unauthorized` when the current password is incorrect and `409 Conflict` when no password has been set.

### `POST /api/v1/auth/password/login`

Authenticates with the selected username and password. Rate limited to 10 requests per minute. Returns the same access and refresh token pair as Google authentication.

Request:

```json
{
  "username": "ada_lovelace",
  "password": "a-long-user-chosen-password"
}
```

Returns `401 Unauthorized` with the same error for an unknown username or incorrect password.

### `POST /api/v1/auth/refresh`

Rotates a refresh token and returns a new token pair. Rate limited to 30 requests per minute.

Request:

```json
{
  "refresh_token": "opaque-refresh-token"
}
```

Response `200 OK`:

```json
{
  "access_token": "jwt",
  "refresh_token": "new-opaque-refresh-token",
  "token_type": "bearer"
}
```

Returns `401 Unauthorized` when the refresh token is invalid, expired, or revoked.

### `POST /api/v1/auth/logout`

Revokes the supplied refresh token.

Request:

```json
{
  "refresh_token": "opaque-refresh-token"
}
```

Response: `204 No Content`.

## Challenge Discussions

Discussion reads are public for published public challenges. Creating comments or replies requires an authenticated user with an active participation (`ACCEPTED` or `IN_PROGRESS`). Comments are body-only, accept `COMMENT` or `QUESTION` as `type`, and are limited to 2,200 characters. Replies are one level deep and use the same limit.

`GET /api/v1/challenges/{slug}/discussions` returns `{ "items": [...], "next_cursor": "..." }`, ordered by newest activity. Pass `cursor` to continue. Replies use the same cursor envelope and are returned oldest-first for conversation order.

Comments and replies are soft-deleted. Authors may edit their own content for 15 minutes and may delete it at any time. Only a question author or challenge creator may resolve a question. Posting is limited to 10 comments or replies per minute per client IP.

Available endpoints:

- `POST /api/v1/challenges/{slug}/discussions`
- `GET /api/v1/discussions/{discussion_id}`
- `PATCH|DELETE /api/v1/discussions/{discussion_id}`
- `GET|POST /api/v1/discussions/{discussion_id}/replies`
- `PATCH|DELETE /api/v1/discussions/{discussion_id}/replies/{reply_id}`
- `PATCH /api/v1/discussions/{discussion_id}/resolve`
- `POST /api/v1/discussions/{discussion_id}/report`
- `POST /api/v1/discussions/{discussion_id}/replies/{reply_id}/report`

## Users

### `DELETE /api/v1/users/me`

Requires authentication. Permanently deletes the authenticated user's account, sessions, owned challenges and groups, and associated database records. Returns `204 No Content`. Account deletion is immediate; a one-month recovery window is not currently supported because there is no retention scheduler or purge workflow.

### `GET /api/v1/users/me/stats`

Requires authentication. The existing activity fields are preserved and rank fields are added:

```json
{
  "active_challenge_count": 3,
  "completed_challenge_count": 16,
  "day_streak": 9,
  "aura_points": 860,
  "activity_days": [
    { "date": "2026-11-04", "active": false },
    { "date": "2026-11-05", "active": true },
    { "date": "2026-11-06", "active": false },
    { "date": "2026-11-07", "active": true },
    { "date": "2026-11-08", "active": false },
    { "date": "2026-11-09", "active": true },
    { "date": "2026-11-10", "active": true }
  ],
  "rank": "E",
  "rank_progress": 9,
  "next_rank": "D",
  "aura_to_next_rank": 9140
}
```

The `timezone` query parameter accepts an IANA timezone (for example, `America/Los_Angeles`) and determines the seven calendar dates returned. It defaults to `UTC` for existing clients. Activity is derived from the same progress, resource-completion, and metric records that update streaks; no separate activity history is stored.

Ranks are based on lifetime Aura and use these centralized thresholds: `E` 0-9,999, `D` 10,000-24,999, `C` 25,000-49,999, `B` 50,000-74,999, `A` 75,000-99,999, and `S` 100,000+. New accounts receive a one-time 100-Aura welcome bonus and start at `E`. Daily quests award 200 Aura. Challenge base rewards are 1,000 for Easy, 2,000 for Medium, 3,250 for Hard, and 4,250 for Extreme, adjusted for estimated effort. `rank_progress` is the percentage through the current interval. `S` always returns `rank_progress: 100`, `next_rank: null`, and `aura_to_next_rank: 0`.

### `GET /api/v1/leaderboard`

Public endpoint. Query parameters:

- `period`: `week`, `month`, or `all_time`; defaults to `week`.
- `metric`: `aura`, `completed`, or `streak`; defaults to `aura`.
- `player_rank`: optional `E`, `D`, `C`, `B`, `A`, or `S` filter.
- `limit`: defaults to 20, range 1-100.
- `offset`: defaults to 0 and must be nonnegative.

Unsupported values, limits above 100, and negative offsets return `422`.

Response:

```json
{
  "period": "week",
  "metric": "aura",
  "entries": [
    {
      "rank": 1,
      "user_id": "user-id",
      "username": "maya_chen",
      "display_name": "Maya Chen",
      "avatar_url": "https://example.com/avatar.png",
      "player_rank": "E",
      "aura_points": 1280,
      "completed_challenge_count": 24,
      "day_streak": 18,
      "metric_value": 1280,
      "is_current_user": false
    }
  ],
  "viewer": {"rank": 3, "metric_value": 860, "user_id": "current-user-id"},
  "total": 1240
}
```

`rank` is leaderboard position; `player_rank` is the E-to-S progression rank. Aura and completion period boundaries use UTC: the current Monday 00:00 for `week`, the first day of the current month at 00:00 for `month`, and no lower bound for `all_time`. Streak rankings use the current streak and require progress during the selected period except for `all_time`.

Entries are ordered by metric descending, aura descending, achievement timestamp ascending, and user ID ascending. Competition ranking is used for equal metric values (`1, 2, 2, 4`), and `viewer.rank` uses the same metric ranking. Pagination is server-side and stable across pages.

Only public users and public, published challenges are included. Deleted, suspended, private, or opted-out users and private/draft challenge completions are excluded. Only public profile fields are returned; email and private challenge data are never exposed. Users with zero activity remain eligible and return zero metric values. `viewer` is null for unauthenticated requests or when the authenticated user is not otherwise eligible for the selected ranking. An opted-out authenticated user still receives their personal `viewer.rank`, calculated among otherwise eligible users, but is omitted from `entries` and `total`; their removal shifts the displayed leaderboard positions accordingly.

### Notification routing payloads

`GET /api/v1/users/me/notifications` preserves routing metadata for clickable notifications:

```json
{
  "notification_type": "FOLLOW",
  "actor_id": "user-a-id",
  "actor_username": "ada",
  "actor_name": "Ada Lovelace",
  "body": "ada started following you.",
  "is_read": false
}
```

Comment replies include the parent comment and challenge route:

```json
{
  "notification_type": "COMMENT_REPLY",
  "actor_id": "user-b-id",
  "actor_username": "grace",
  "actor_name": "Grace Hopper",
  "challenge_id": "challenge-id",
  "challenge_slug": "learn-debugging",
  "discussion_id": "parent-comment-id",
  "reply_id": "reply-id",
  "body": "grace replied to your comment.",
  "is_read": false
}
```

The same routing fields are included in FCM data payloads. Direct invitation notifications use `invitation_id` and `invitation_status`; group challenge invitation notifications use `group_invitation_id`.
`EVIDENCE_APPROVED` notifications also include `submission_id`, `challenge_id`,
`challenge_slug`, `challenge_title`, `aura_rewarded`, and `day_streak` so the app
can reopen the completed challenge and its reward details.

### `GET /api/v1/users/username-availability?username={username}`

Checks availability for a username. Rate limited to 60 requests per minute. Usernames must be 3-24 characters and contain only letters, numbers, or underscores. Reserved usernames listed in [`reserved_usernames.json`](reserved_usernames.json) are reported as unavailable.

Response `200 OK`:

```json
{
  "username": "ada_lovelace",
  "available": true
}
```

Returns `422 Unprocessable Entity` for an invalid username.

### `GET /api/v1/users/{username}`

Public profile view. The response includes the user’s current E-to-S `rank`, calculated from lifetime aura using the same thresholds as personal stats and the leaderboard. The `completed_challenges` collection contains only challenges that are both `PUBLIC` and `PUBLISHED`, and that the user has completed. Private, draft, active, and incomplete challenges are excluded. The completed challenge count uses the same filter.

### `GET /api/v1/users/{user_id}/follow-status`

Requires authentication. Returns whether the authenticated user follows the specified user.

Response `200 OK`:

```json
{
  "is_following": true
}
```

Following a user with `POST /api/v1/users/{user_id}/follow` creates a `FOLLOW` notification for the followed user. The notification includes the follower's `actor_id` and is also sent to active push tokens when Firebase is configured.

### `POST /api/v1/users/me/username`

Requires authentication. Sets the current user's first username.

Request:

```json
{
  "username": "ada_lovelace"
}
```

Response `201 Created`:

```json
{
  "username": "ada_lovelace"
}
```

Returns `409 Conflict` when a username already exists for the caller or is unavailable.

### `PATCH /api/v1/users/me/username`

Requires authentication. Updates the current user's username. The request, response, and validation rules are the same as `POST /api/v1/users/me/username`.

Returns `409 Conflict` when the requested username is unavailable.

### `GET /api/v1/users/me/profile`

Requires authentication. Returns the current user's profile, including the
boolean `is_admin` flag. This flag is only present on the authenticated
self-profile response and is not included in public user profiles. The response
also includes `show_on_leaderboard`, which defaults to `true` and controls
whether the user appears in public leaderboard entries.

### `PATCH /api/v1/users/me/profile`

Requires authentication. Accepts `multipart/form-data` with optional `name`, `bio`, and `avatar` fields. The `avatar` field must be an image file and replaces the current profile avatar in blob storage.

### `PATCH /api/v1/users/me/leaderboard-preference`

Requires authentication. Updates whether the current user appears in public
leaderboard entries. Send JSON `{"show_on_leaderboard": false}` to opt out or
`{"show_on_leaderboard": true}` to opt back in. The response contains the
updated `show_on_leaderboard` value. Opting out does not hide the user's own
`viewer.rank` when they view the leaderboard.

### `GET /api/v1/users/me/followers?search={search}&limit={limit}&offset={offset}`

Requires authentication. Lists the authenticated user's followers for selecting challenge invitees. `search` matches usernames and display names case-insensitively. `limit` defaults to `20` and must be 1-100.

### `GET /api/v1/users/me/invitations`

Requires authentication. Lists pending challenge invitations addressed to the authenticated user, newest first.

### `POST /api/v1/users/me/push-tokens`

Requires authentication. Registers or reactivates an FCM device token for the authenticated user. The client should call this after sign-in and whenever Firebase refreshes the token.

Request:

```json
{
  "token": "fcm-registration-token",
  "platform": "android"
}
```

`platform` must be `ios`, `android`, or `web`. The token is associated with the authenticated user; clients must not send a user ID.

### `DELETE /api/v1/users/me/push-tokens/{token}`

Requires authentication. Removes the authenticated user's registered FCM token. Call this when signing out if the device should stop receiving that user's pushes.

## Groups

### `POST /api/v1/groups`

Requires authentication. Creates a group and makes the creator its first active member.

Request:

```json
{
  "name": "Distributed Systems Study",
  "description": "A focused study group.",
  "visibility": "PRIVATE"
}
```

`visibility` is `PUBLIC` or `PRIVATE` and defaults to `PUBLIC`.

### `GET /api/v1/groups`

Requires authentication. Lists public groups. Supports `limit` (1-100, default 20) and `offset` (default 0). Each group includes the caller's `membership_status` when applicable.

### `GET /api/v1/groups/me`

Requires authentication. Lists every group where the authenticated user has active membership. This is also the group collection included in authenticated and public user profile responses as `groups`.

### `GET /api/v1/groups/{group_id}`

Requires authentication. Returns a group and its active member count.

### `POST /api/v1/groups/{group_id}/join`

Requires authentication. Joins a public group immediately and returns an `ACTIVE` membership. For a private group, creates a `PENDING` request for the creator's approval. Repeated requests return `409 Conflict`.

### `DELETE /api/v1/groups/{group_id}/leave`

Requires authentication. Removes the caller's active membership or pending request. If the creator is the only active member, leaving deletes the group. If other active members remain, the creator must choose one as the new creator:

```json
{
  "new_creator_id": "active-member-user-id"
}
```

The ownership transfer and creator's departure happen atomically. The selected creator must be another active member of the same group.

### `DELETE /api/v1/groups/{group_id}`

Requires authentication by the group creator. Permanently deletes the group and its memberships, messages, challenge invitations, and group notifications. Other users receive `403 Forbidden`.

### `GET /api/v1/groups/{group_id}/join-requests`

Requires authentication by the group creator. Lists pending requests with the requester's user information.

### `POST /api/v1/groups/{group_id}/join-requests/{user_id}/approve`

Requires authentication by the group creator. Converts the pending request to an active membership.

### `DELETE /api/v1/groups/{group_id}/join-requests/{user_id}`

Requires authentication by the group creator. Rejects and removes the pending request.

### `GET /api/v1/groups/{group_id}/messages`

Requires active group membership. Returns `{ "items": [...], "limit": 50, "offset": 0 }` in chronological order. Normal messages retain their body and author fields and have `type: "TEXT"`.

Challenge invitation messages have `type: "CHALLENGE_INVITATION"` and include:

```json
{
  "id": "message-id",
  "group_id": "group-id",
  "type": "CHALLENGE_INVITATION",
  "body": "Alex invited the group to join a challenge.",
  "created_at": "2026-09-30T12:00:00Z",
  "challenge_invitation": {
    "id": "invitation-id",
    "challenge_id": "challenge-id",
    "challenge_slug": "challenge-slug",
    "challenge_title": "Challenge title",
    "status": "OPEN",
    "my_response": "PENDING",
    "response_counts": { "pending": 4, "accepted": 2, "declined": 1 }
  }
}
```

`my_response` is calculated for the authenticated caller. Counts are visible to active group members; the invitation message remains in chat after individual responses.

### `POST /api/v1/challenges/{challenge_slug}/group-invitations`

Requires the caller to be an active member of the group and an active participant in the published, public challenge. The caller is excluded, as are active group members who already participate in the challenge. Only active members at creation time receive `PENDING` response records.

Request:

```json
{ "group_id": "group-id" }
```

Response `201 Created` contains `invitation_id` and the created typed group message. A second open invitation for the same challenge and group returns `409 Conflict`. Invitations expire after 30 days; removed members cannot respond, and members joining later are not added to an existing invitation. Once all recorded members respond, the invitation is closed and a later invitation may be created.

### `POST /api/v1/group-invitations/{invitation_id}/respond`

Requires active membership and a response record for the invitation. A response can be `ACCEPTED` or `DECLINED`:

```json
{ "response": "ACCEPTED" }
```

Acceptance creates normal participation for the responding user only and enforces the five-active-challenge limit. Declining only updates that member's response. Repeated responses return `409 Conflict`; expired invitations return `410 Gone`.

Response `200 OK`:

```json
{
  "invitation_id": "invitation-id",
  "response": "ACCEPTED",
  "participation": { "id": "participation-id", "challenge_id": "challenge-id" },
  "response_counts": { "pending": 3, "accepted": 3, "declined": 1 }
}
```

Unauthenticated requests return `401`, non-members or non-invitees return `403`, missing resources return `404`, duplicate/already-responded/already-participating requests return `409`, and malformed bodies return `422`, all using `{ "detail": "Human-readable explanation." }`.

## Challenges

### `GET /api/v1/challenges?limit={limit}&offset={offset}`

Lists public Major Challenges, newest first. `limit` defaults to `20` and must be 1-100. `offset` defaults to `0` and must be non-negative.

Response `200 OK`: an array of [Challenge](#challenge-object) objects.

### `GET /api/v1/challenges/private?limit={limit}&offset={offset}`

Requires authentication. Lists the authenticated user's private challenges, newest first. `limit` defaults to `20` and must be 1-100. `offset` defaults to `0` and must be non-negative.

Response `200 OK`: an array of [Challenge](#challenge-object) objects with `status` and `visibility` set to `PRIVATE`.

### `GET /api/v1/challenges/{slug}`

Gets one public, published challenge by slug.

Response `200 OK`: a [Challenge](#challenge-object) object.

Returns `404 Not Found` when no public, published challenge matches the slug.

### `GET /api/v1/challenges/{slug}/detail`

Returns the complete challenge journey read model. Authentication is optional:
anonymous callers receive public metadata, aggregate statistics, and participant
previews; the authenticated caller's participation supplies personal metric
values and `attempts`. Callers without participation receive challenge metric
definitions without personal values and no attempts.

Response `200 OK`:

```json
{
  "challenge": "Challenge object",
  "stats": {
    "participant_count": 47,
    "completed_participant_count": 12
  },
  "metrics": [
    {
      "key": "speed",
      "label": "Speed",
      "kind": "RATE",
      "unit": "WPM",
      "current": 42,
      "target": 60,
      "best": 46,
      "average": 41,
      "direction": "AT_LEAST",
      "is_primary": true,
      "format": "INTEGER"
    }
  ],
  "requirements": [],
  "milestones": [],
  "attempts": [],
  "participants": [],
  "verification": {
    "type": "SELF_REPORTED",
    "kind": "SELF_REPORTED",
    "provider": null,
    "evidence": {
      "allowed_types": ["TEXT", "FILE"],
      "requires_file": false,
      "requires_explanation": false,
      "max_file_size_bytes": null,
      "max_duration_seconds": null,
      "allowed_mime_types": []
    },
    "completion": {
      "mode": "SELF_CONFIRMATION",
      "requires_review": false
    },
    "requirements": [],
    "required_runs": 1,
    "instructions": "Submit evidence that demonstrates the target metric and satisfies the challenge requirements."
  },
  "verification_state": {
    "status": "NOT_STARTED",
    "submission_id": null,
    "rejection_reason": null,
    "can_retry": true
  }
}
```

`milestones` are ordered by `order_index`; each status is `LOCKED`, `CURRENT`,
or `COMPLETED`. Each milestone may include a `resources` array containing
`resource_id` and `required`, linking the milestone to the challenge's resource
collection. `attempts` are newest first and limited to the latest 20
progress records. `participants` are limited to five previews, while `stats`
always contains complete counts. `verification.kind` is one of
`SELF_REPORTED`, `VIDEO_UPLOAD`, or `EXTERNAL_ACCOUNT`. `completion.mode` is
one of `AUTOMATIC`, `REVIEW`, or `SELF_CONFIRMATION`. `verification_state.status`
is one of `NOT_STARTED`, `READY`, `PENDING`, `PROCESSING`, `VERIFIED`, or
`REJECTED`.

For `VIDEO_UPLOAD`, the canonical evidence configuration is `VIDEO`, required,
with a 50 MiB maximum, 120-second maximum duration, and MIME types
`video/mp4` and `video/quicktime`; completion is `REVIEW` and requires review.
For `EXTERNAL_ACCOUNT`, `provider` contains the provider ID, display name,
connection URL, optional verification URL, current connection state, account
when connected, and any provider-specific `input_fields` the client must render.
For Chess.com Rapid rating challenges, the input field is `chess_com_user_id`
(the player's Chess.com username). When `verify_url` is present, the client
should render those fields and submit them to that endpoint.

### `POST /api/v1/challenges`

Requires authentication. Creates a private challenge owned by the caller. Accepts `multipart/form-data` with a `payload` field containing the challenge JSON, an optional `image` file, and one `resource_files` file for each resource in `payload.resources`, in the same order.

Request:

```json
{
  "title": "Build a personal knowledge system",
  "image_url": null,
  "resources": [
    {
      "title": "Getting Started",
      "url": null,
      "resource_type": "LINK",
      "rationale": "Provides the foundation for the challenge."
    }
  ],
  "short_description": "Create a system for capturing and finding useful knowledge.",
  "full_description": "Define the workflow, choose tools, and create an initial set of notes.",
  "difficulty_level": "BEGINNER",
  "estimated_effort_min_minutes": 60,
  "estimated_effort_max_minutes": 180,
  "verification_type": "SELF_REPORTED"
}
```

Response `201 Created`: a [Challenge](#challenge-object) object with `status` and `visibility` set to `PRIVATE`.

Rules:

- `title`: 3-160 characters.
- `image`: optional JPEG, PNG, or WebP file; the default image is used when omitted.
- `resources`: 1-20 resources.
- Each resource requires a corresponding uploaded `resource_files` file.
- `short_description`: 1-300 characters.
- `full_description`: at least 1 character.
- Each resource `title` is 1-160 characters and `rationale` is 1-1000 characters.
- `estimated_effort_min_minutes` and `estimated_effort_max_minutes`, when provided, must be at least 1; minimum cannot exceed maximum.
- `aura_points` is calculated by the backend from difficulty and estimated effort; challenge creators do not provide it.

### `POST /api/v1/admin/challenges`

Requires an authenticated admin. Creates a private challenge draft for admin review and testing. The JSON body uses the challenge fields from `POST /api/v1/challenges`, and must include `verification_instructions` and at least one milestone. Each milestone contains a `title`, `description`, `target_value`, and `resource_order_indexes` referencing resources in the request. Resources may include a `required` boolean, defaulting to `true`.

Response `201 Created`: a [Challenge](#challenge-object) object with `status` and `visibility` set to `PRIVATE`.

## Daily Quests

Daily Quests are short standalone activities, separate from Major Challenges. The user resolves “today” in an IANA timezone, defaulting to the saved user timezone (`UTC` initially). An attempt stores its local date and timezone at creation and expires at midnight in that saved timezone, including DST transitions. Quiz scoring, rewards, streak updates, and completion state are authoritative on the backend.

### `POST /api/v1/admin/daily-quests`

Requires an authenticated admin. Creates a private draft. Fields include title, descriptions/instructions, category (`KNOWLEDGE`, `PHYSICAL`, `CREATIVE`, `PRACTICAL`, or `MENTAL`), estimated minutes (5-15), verification type (`QUIZ`, `IMAGE`, or `VIDEO`), and optional resource URL and `related_challenge_id`. `aura_reward` is accepted for compatibility but ignored; every Daily Quest is created with a 200-point reward.

For `QUIZ`, provide `questions`; each contains `prompt`, 2-6 `options`, and `correct_option_index`. Quiz questions are required for `QUIZ` and rejected for media quests. Correct answers are returned only by admin endpoints. User-facing quest responses never contain answer keys.

### `GET /api/v1/admin/daily-quests`

Requires an authenticated admin. Lists draft and published quests, including quiz answer keys for author review.

### `POST /api/v1/admin/daily-quests/{quest_id}/schedule`

Requires an authenticated admin. Publishes a draft for one calendar date. Only one quest may be scheduled per date.

```json
{ "local_date": "2026-11-17" }
```

### `GET /api/v1/daily-quests/today?timezone={iana_timezone}`

Requires authentication. Returns today's quest, local date, UTC expiry, and current attempt state. The timezone is optional and defaults to the user's saved timezone (`UTC` initially). Invalid IANA timezones return `422`. For a quiz quest, `quest.questions` is empty until a server-timed session issues the current question. When configured, `quest.related_major_challenge` contains `{id, slug, title, deep_link}`. Existing attempts retain their saved timezone and expiry.

### `POST /api/v1/daily-quests/today/start?timezone={iana_timezone}`

Requires authentication. Creates or returns the user's single attempt for the local date and saves the supplied timezone preference for newly created attempts.

### `POST /api/v1/daily-quests/today/quiz/session?timezone={iana_timezone}`

Requires authentication. Starts a quiz session or returns its currently active question (idempotent reconnect). The server starts a new question deadline when issuing each question. `DAILY_QUEST_QUESTION_SECONDS` defaults to 30. The response omits correct answers:

```json
{
  "session_id": "quiz-session-id",
  "attempt_id": "attempt-id",
  "attempt_number": 1,
  "question": {
    "id": "question-id",
    "order_index": 0,
    "prompt": "Question text",
    "options": ["A", "B"]
  },
  "question_index": 0,
  "question_number": 1,
  "total_questions": 5,
  "seconds_per_question": 30,
  "answer_deadline_at": "2026-11-18T12:00:30Z",
  "timed_out": false,
  "result": null
}
```

### `POST /api/v1/daily-quests/today/quiz/sessions/{session_id}/answer`

Requires authentication by the attempt owner. Send one answer at a time:

```json
{ "question_index": 0, "answer_option_index": 1 }
```

Send `answer_option_index: null` to explicitly skip. Answers received at or after the server deadline are ignored and recorded as incorrect; the response advances to the next question. The client cannot request or submit a future question before the server issues it. The final response has `question: null` and a trusted `result` containing score, pass/fail, attempts remaining, Aura awarded, updated streak, completion status/date, and related Major Challenge details when configured. Replaying the same answer index returns the current persisted response without scoring or rewarding again; stale/out-of-order indexes return `409`.

A score of at least 80% completes the quest. Users have two scored sessions total: an initial attempt and one retry. The retry becomes available after a failed first session; a second failure sets status `FAILED`. An active session is resumed rather than consuming another retry. If the attempt's saved local-day deadline passes, it becomes `EXPIRED`; further answers and new sessions return `410 Gone`, and no completion reward is granted.

Final result example:

```json
{
  "attempt_id": "attempt-id",
  "status": "COMPLETED",
  "score_percent": 80,
  "passed": true,
  "quiz_attempt_count": 1,
  "quiz_attempts_remaining": 0,
  "aura_awarded": 200,
  "day_streak": 5,
  "completion_status": "COMPLETED",
  "completion_date": "2026-11-18",
  "related_major_challenge": null
}
```

The legacy `POST /api/v1/daily-quests/today/quiz?timezone={iana_timezone}` route remains for compatibility but returns `409 Conflict` and directs clients to the sequential session flow. An all-at-once answer array cannot prove per-question timing.

### `POST /api/v1/daily-quests/today/evidence?timezone={iana_timezone}`

Requires authentication. Accepts multipart form data with a `file` field. Images are limited to 10 MiB; videos are limited to 50 MiB. Evidence is stored in the private evidence bucket and enters `PENDING_REVIEW`; upload alone does not award Aura or streak credit. Duplicate submissions are rejected, and the private evidence URL is never included in user responses or notifications.

### `GET /api/v1/daily-quests/attempts/{attempt_id}/result`

Requires authentication. Only the attempt owner may fetch the result; foreign and unknown IDs both return `404`. Returns historical attempt state without relying on the current `/today` quest:

```json
{
  "attempt_id": "attempt-id",
  "status": "COMPLETED",
  "completion_status": "COMPLETED",
  "completion_date": "2026-11-18",
  "completed_at": "2026-11-18T12:00:30Z",
  "aura_awarded": 200,
  "day_streak": 5,
  "timezone": "America/Los_Angeles",
  "score_percent": null,
  "related_major_challenge": null
}
```

Completion date, saved IANA timezone, awarded Aura, and streak-at-completion are persisted against the attempt. The reward reference is uniquely constrained in the database.

### `GET /api/v1/admin/daily-quests/attempts/{attempt_id}/evidence-url`

Requires an authenticated admin. Returns a short-lived URL for the private submission. This URL is never included in notifications or user result payloads.

### `GET /api/v1/admin/daily-quests/attempts?status=PENDING_REVIEW`

Requires an authenticated admin. Lists attempts in the requested status, defaulting to `PENDING_REVIEW`, with a maximum of 100 results.

### `GET /api/v1/admin/daily-quests/attempts/{attempt_id}`

Requires an authenticated admin. Returns attempt details without exposing the private evidence URL.

### `POST /api/v1/admin/daily-quests/attempts/{attempt_id}/review`

Requires an authenticated admin. Approves or rejects a pending image/video submission. Approval awards Aura and streak credit once, persists the attempt result, then creates an in-app notification and best-effort FCM push. Rejection does not award or notify. A repeated review returns `409`. Request body: `{ "decision": "APPROVE", "note": "..." }` or `{ "decision": "REJECT", "note": "..." }`.

### Daily Quest notifications

The in-app notification list and FCM `data` payload include the same stable routing fields. A live notification payload is:

```json
{
  "notification_type": "DAILY_QUEST_LIVE",
  "daily_quest_id": "quest-id",
  "daily_quest_local_date": "2026-11-18",
  "daily_quest_attempt_id": "",
  "deep_link": "nerdmaxxing://daily-quest/2026-11-18"
}
```

An approval notification uses `notification_type: DAILY_QUEST_APPROVED`, the same quest/date fields, `daily_quest_attempt_id: "attempt-id"`, and `deep_link: nerdmaxxing://daily-quest/result/attempt-id`. Payloads never include private evidence URLs. A unique dedupe key prevents duplicate live notifications per user/quest/local date and duplicate approval notifications per attempt.

Live notifications are evaluated per user's saved IANA timezone at `DAILY_QUEST_NOTIFICATION_TIME` (24-hour `HH:MM`, default `09:00`). Python `ZoneInfo` applies current daylight-saving rules. A periodic run after the configured local time sends a late-published quest as soon as it is available that day; it does not send for an earlier local date. Users whose attempt is already `COMPLETED` are skipped.

### Scheduler and deployment

`GET /api/v1/daily-quests/internal/notifications/run` requires `Authorization: Bearer <CRON_SECRET>` and returns `{ "notifications_created": 0 }`. The Vercel Hobby plan permits one cron run per day, so `vercel.json` runs this endpoint at `21:00 UTC`, after the default `09:00` local notification time has arrived worldwide. Hobby scheduling may be delayed by up to an hour. If `DAILY_QUEST_NOTIFICATION_TIME` is changed, adjust the cron hour to 12 hours after that configured time (modulo 24) so users in the westernmost time zones have reached their notification time. Configure `CRON_SECRET`, `DAILY_QUEST_NOTIFICATION_TIME` (optional, defaults to `09:00`), and `DAILY_QUEST_QUESTION_SECONDS` (optional, defaults to `30`). Configure `FIREBASE_PROJECT_ID`, `FIREBASE_CLIENT_EMAIL`, and `FIREBASE_PRIVATE_KEY` for push delivery; persisted in-app notifications still work without Firebase. Application startup creates the quiz session table and applies additive columns/indexes to existing databases.

Major Challenge progress does not advance the daily streak. The streak changes only when a Daily Quest is successfully completed.

## Challenge Invitations

### `POST /api/v1/challenges/{slug}/invitations`

Requires authentication and an existing participation in the challenge. Invites one of the caller's followers.

Request:

```json
{
  "invitee_id": "user-id"
}
```

Response `201 Created`: a pending invitation. The invitee receives an in-app notification whose body identifies the challenger and challenge.

Returns `403 Forbidden` when the target does not follow the caller, or when the caller has not joined the challenge. Returns `409 Conflict` when the invitation was already accepted or the target already participates.

### `POST /api/v1/invitations/{invitation_id}/accept`

Requires authentication by the invited user. Accepts the invitation and creates an accepted participation. The normal five-active-challenge limit applies.

Response `200 OK`: a [Participation](#participation-object) object.

### `POST /api/v1/invitations/{invitation_id}/decline`

Requires authentication by the invited user. Marks the pending invitation as `DECLINED` and returns the invitation.

### `POST /api/v1/challenges/{slug}/invite-link`

Requires authentication and an existing participation in the challenge. Creates a random, expiring link valid for 30 days. The token is stored hashed and the returned URL can be shared through any messaging app.

Response `200 OK`:

```json
{
  "url": "https://app.example.com/challenge-invites/token",
  "inviter_id": "user-id",
  "inviter_username": "ada_lovelace",
  "challenge_id": "challenge-id",
  "expires_at": "2026-10-05T12:00:00Z"
}
```

The URL base is configured with `APP_BASE_URL` and defaults to `http://localhost:3000`.

### `GET /api/v1/invitations/links/{token}`

Public endpoint. Returns the challenge title, inviter, and link status so a client can render a preview before sign-in.

### `POST /api/v1/invitations/links/{token}/accept`

Requires authentication. Accepts a valid share link and creates an accepted participation. Share links are available to any user except the inviter and are subject to the five-active-challenge limit.

### `GET /api/v1/users/me/notifications?unread_only={boolean}&limit={limit}&offset={offset}`

Requires authentication. Lists the authenticated user's in-app notifications, newest first. Set `unread_only=true` to filter to unread notifications. Challenge invitation notifications include the current `invitation_status`, so the status remains accurate after accepting or declining.

Notification response example:

```json
{
  "id": "notification-id",
  "notification_type": "CHALLENGE_INVITATION",
  "title": "New challenge invitation",
  "body": "ada_lovelace challenged you to Build a habit.",
  "invitation_id": "invitation-id",
  "invitation_status": "ACCEPTED",
  "is_read": true,
  "created_at": "2026-09-13T12:00:00Z"
}
```

### `PATCH /api/v1/notifications/{notification_id}/read`

Requires authentication. Marks an owned notification as read.

## Participation

### `GET /api/v1/participation/me`

Requires authentication. Lists all of the current user's challenge participations, most recently active first.

Response `200 OK`: an array of [Participation](#participation-object) objects.

### `POST /api/v1/participation/challenges/{slug}/accept`

Requires authentication. Accepts a public, published challenge.

Response `201 Created`: a [Participation](#participation-object) object.

Returns `404 Not Found` for an unknown or non-public challenge. Returns `409 Conflict` when already accepted or when the caller already has five `ACCEPTED` or `IN_PROGRESS` participations.

### `PATCH /api/v1/participation/{participant_id}`

Requires authentication. Changes the caller's participation state.

Request:

```json
{
  "status": "IN_PROGRESS"
}
```

Response `200 OK`: a [Participation](#participation-object) object.

Permitted transitions:

| Current status | Allowed target statuses |
| --- | --- |
| `ACCEPTED` | `IN_PROGRESS`, `PAUSED`, `REMOVED` |
| `IN_PROGRESS` | `PAUSED`, `REMOVED` |
| `PAUSED` | `IN_PROGRESS`, `REMOVED` |

Returns `404 Not Found` for a participation not owned by the caller and `409 Conflict` for an invalid transition.

### `DELETE /api/v1/participation/{participant_id}`

Requires authentication. Unenrolls the caller from the challenge and deletes the participation and its progress logs.

Response `204 No Content`.

Returns `404 Not Found` for a participation not owned by the caller.

### `POST /api/v1/participation/{participant_id}/progress`

Requires authentication. Logs challenge-defined metrics and an optional note for an active participation. `hours_spent` is optional and must be greater than 0 and no more than 24 when supplied. Unknown metric keys and invalid values are rejected.

```json
{
  "metrics": {
    "distance": 6.4,
    "duration": 38
  },
  "note": "Built the first prototype."
}
```

Response `201 Created`: a progress log object. Logging progress updates the participation activity timestamp and the user's streak. A streak resets to `0` after more than 24 hours without a progress log.

### `GET /api/v1/participation/{participant_id}/progress`

Requires authentication. Lists progress logs for a participation owned by the caller, newest first.

### `POST /api/v1/participation/{participant_id}/milestones/{milestone_id}/resources/{resource_id}/complete`

Requires authentication and an active participation owned by the caller. Marks an attached milestone resource as complete. The operation is idempotent.

Request:

```json
{
  "resource_minutes": 25,
  "milestone_minutes": 90,
  "note": "Completed the wrist and shoulder preparation routine.",
  "log_progress": true
}
```

Response `200 OK` includes `resource_id`, `milestone_id`, `completed`, `completed_at`, resource timing, `milestone_status`, `milestone_completed`, `challenge_status`, and `ready_for_proof`. When all required resources in all milestones are complete, `challenge_status` is `READY_FOR_PROOF` and `ready_for_proof` is `true`.

### `POST /api/v1/participation/{participant_id}/metric-attempts`

Requires authentication and an active participation owned by the caller. Records a configured challenge metric attempt and evaluates it against the metric target.

```json
{
  "metric_key": "typing_speed",
  "value": 60,
  "unit": "WPM",
  "note": "Completed a timed typing test."
}
```

The response includes the attempt ID, metric, value, unit, timestamp, and `meets_target`.

### `GET /api/v1/users/me/stats`

Requires authentication. Returns the current user's activity summary: `active_challenge_count`, `completed_challenge_count`, `day_streak`, `aura_points`, and `activity_days` for the latest seven local dates. Pass the IANA `timezone` query parameter to use the user's local calendar; it defaults to `UTC`.

## External Linking
### Chess.com account linking

OAuth is not assumed or faked. The current MVP uses Chess.com's documented
public profile API: `POST /api/v1/integrations/chess_com/start` validates the
profile and returns a cryptographically random, expiring code. The user
temporarily places that exact code in the public Chess.com profile `Location`
field. `POST /api/v1/integrations/chess_com/confirm` fetches the profile again
server-side, verifies the player ID and exact location code, consumes the
single-use challenge, and links the account transactionally. This profile proof
is not equivalent to OAuth and is intentionally replaceable.

`GET /api/v1/integrations/chess_com/status` returns the authenticated user's
verified connection. `DELETE /api/v1/integrations/chess_com/disconnect`
removes it and invalidates pending challenges. `GET
/api/v1/integrations/chess_com/rating/rapid` fetches a short-lived server-side
cache of the public Rapid rating and returns its observation timestamp.

`POST /api/v1/integrations/chess_com/check` is an unauthenticated, read-only,
rate-limited diagnostic endpoint. It accepts a Chess.com username and returns
the public profile Location, latest Rapid rating, and whether that rating is at
least 1000. It does not verify account ownership, link an account, complete a
challenge, or award Aura; clients must not treat it as approval.

The legacy `POST /api/v1/integrations/chess_com/connect` endpoint returns `410`
and cannot create an unverified link. Chess.com requests use the configured
identifiable `CHESS_COM_USER_AGENT`; no login scraping or client-supplied
ratings are accepted.

## Evidence

### `POST /api/v1/evidence/participation/{participant_id}`

Requires authentication. Submits evidence for the caller's existing challenge participation. The participation must be `ACCEPTED`, `IN_PROGRESS`, or `PAUSED` (or `READY_FOR_PROOF` for legacy self-reported flows); the challenge ID is taken from that participation, so evidence cannot exist without a challenge. The video is stored privately in the R2 bucket configured by `R2_EVIDENCE_BUCKET`.

Request:

```text
explanation=I completed the work and published the notes.
text_content=I completed the work and learned the key concepts.
external_url=https://example.com/legacy-proof
file=<uploaded evidence file>
```

For `SELF_REPORTED`, the existing explanation, text, external URL, and file
behavior remains supported. For `VIDEO_UPLOAD`, `file` and `explanation` are
required, the file must use the challenge's allowed MIME type, must not exceed
the configured byte limit, and is marked `PROCESSING`; duration is checked when
`ffprobe` is available. For `EXTERNAL_ACCOUNT`, the configured provider must be
connected by the authenticated user; provider usernames are never accepted
from the client. Each participant can have one pending, processing, or verified
submission.

Response `201 Created`:

```json
{
  "id": "submission-id",
  "status": "PENDING"
}
```

`status` is one of `PENDING`, `PROCESSING`, `VERIFIED`, or `REJECTED`.
Evidence contents and private object URLs are only available to admins. The
submitter receives the submission ID and status, and can query its verdict
without accessing the evidence itself.

For video uploads from clients that enforce a request payload limit (such as
Vercel serverless functions), use the direct-upload flow:

1. `POST /api/v1/evidence/participation/{participant_id}/upload-url` with
   `file_name`, `content_type`, and `file_size` query parameters. The response
   contains a short-lived `upload_url` and `storage_key`.
2. Upload the video bytes directly to `upload_url` with an HTTP `PUT`, using
   the returned `Content-Type`.
3. Submit the evidence to the endpoint above without a `file`, using the
   fields `uploaded_key`, `uploaded_file_name`, `uploaded_content_type`, and
   `uploaded_file_size`, together with the required `explanation`.

The API verifies that the uploaded object belongs to the caller's challenge,
matches the declared size and MIME type, and is within the challenge limit.

### `POST /api/v1/evidence/participation/{participant_id}/text`

Requires authentication. Submits text-only evidence for an active participation.
The challenge must allow `TEXT` evidence and must not require a file. The request
is JSON; `text_content` is required and must contain non-whitespace text
(maximum 20,000 characters). `explanation` is optional (maximum 5,000
characters), but is required when the challenge's evidence configuration sets
`requires_explanation` to `true`. The submission enters `PENDING` review and
uses the same duplicate-submission and participation-state rules as the
multipart evidence endpoint. Admin evidence responses include the submitted
`text_content`; non-admin responses do not expose it.

Request:

```json
{
  "text_content": "I completed the challenge and learned the key concepts.",
  "explanation": "I followed the challenge instructions."
}
```

### `POST /api/v1/evidence/participation/{participant_id}/chess_com/verify`

Requires authentication and an active participation in an `EXTERNAL_ACCOUNT`
challenge configured with the `chess_com` provider and `rapid_rating`
requirements. The JSON body contains `chess_com_user_id`, the player's
Chess.com username. For a first-time link or account change, the public
Chess.com `Location` must match the authenticated user's unique normalized
NerdMaxxing username (case-insensitively), not the internal UUID.
An account already linked to the caller remains valid if that marker has since
been removed. The server fetches the latest Rapid
rating and evaluates the challenge's configured requirements. A Chess.com
player ID already linked to another NerdMaxxing user cannot be reused.

The response body is the JSON boolean `true` or `false`. `true` means the
evidence was verified, the participation completed, and Aura was awarded once.
`false` means the profile marker, account uniqueness, or rating requirements
were not satisfied. Chess.com API errors return an appropriate error response
instead of being treated as a failed verification.

Request:

```json
{
  "chess_com_user_id": "player"
}
```

### `GET /api/v1/evidence/status/{challenge_id}`

Requires authentication. Uses the authenticated user and returns whether they
have a pending, processing, or verified evidence submission for the given
challenge. Rejected submissions return `false` so the user can submit again.

Response `200 OK`:

```json
{
  "has_submitted": true
}
```

### `GET /api/v1/evidence/{submission_id}`

Requires the submission owner or an admin. Returns evidence metadata, the saved
`aura_rewarded` and `day_streak` values after verification, and a one-hour
presigned `video_url`. Evidence is never exposed through a public R2 URL.

### `GET /api/v1/evidence/admin/active?limit={limit}&offset={offset}`

Requires an admin account. Lists evidence awaiting review (`PENDING` or
`PROCESSING`), oldest submissions first. `limit` defaults to 20 and must be
1-100; `offset` defaults to 0 and must be non-negative. Each item includes the
evidence response, including private file URLs available to admins.

Response `200 OK`:

```json
{
  "items": [],
  "total": 0,
  "limit": 20,
  "offset": 0
}
```

### `POST /api/v1/evidence/{submission_id}/verify`

Requires an admin account. Approves or rejects a pending submission and stores
an optional note as the review reason. Approval completes the challenge,
publishes it as `PUBLIC`, and awards aura once for that evidence submission.
The approved challenge then appears in the user's public completed-challenges
profile. Rejection does not change the challenge's visibility.

Request:

```json
{
  "decision": "APPROVE",
  "note": "The submitted proof meets the challenge requirements."
}
```

`decision` must be `APPROVE` or `REJECT`; `note` may be omitted or `null`.
The response is the reviewed evidence submission. Rejected submissions return
the participation to `IN_PROGRESS` so the user can submit evidence again.
After either decision, uploaded files are deleted from blob storage, evidence
item rows, the submission explanation, and external-account proof values are
removed, and the response contains no evidence content. The submission's review
status, note, and reward metadata remain available for result and idempotency
checks.
Evidence responses include `day_streak`, the submitter's streak snapshot at
approval. The streak advances on consecutive local dates with at least one
completed daily quest or verified major challenge. They also include
`aura_rewarded`, the aura amount awarded for the submission (zero before
approval). Both values are saved and remain available from the evidence GET
route and the owner-facing approval-status route.
The submitter receives an `EVIDENCE_APPROVED` or `EVIDENCE_REJECTED`
notification. On approval, each follower of the submitter also receives a
`FOLLOWING_CHALLENGE_COMPLETED` notification. Notifications are persisted and
push delivery is attempted when Firebase is configured.

### `GET /api/v1/evidence/{submission_id}/is-approved`

Requires authentication by the submission owner or an admin. Returns the
verdict, reviewer note, `aura_rewarded`, and `day_streak` without evidence
contents.

Response `200 OK`:

```json
{
  "is_approved": false,
  "note": "Please provide clearer proof."
}
```

### `DELETE /api/v1/evidence/{submission_id}`

Requires authentication by the uploader or an admin. Deletes the video from R2 and removes its database records. Returns `204 No Content`.

### Seeded verification challenges

The seed script creates these stable public challenges:

| Slug | Kind | Key behavior |
| --- | --- | --- |
| `daily-reading` | `SELF_REPORTED` | Explanation required; admin review |
| `one-minute-plank` | `VIDEO_UPLOAD` | MP4/MOV, 50 MiB, 120 seconds, duration at least 60 seconds, review required |
| `chess-rated-game` | `EXTERNAL_ACCOUNT` | `chess_com`, one rated game, automatic completion |

The mock Chess.com account is `provider_user_id=seed-chess-user-1`,
`username=demo_player`. It is test data only; no real OAuth or provider
credentials are used.

## Discover

### `GET /api/v1/discover`

Authentication is optional. Anonymous callers receive public feed data and an
empty `recommended` collection. Authenticated recommendations exclude completed
and active challenges. Every challenge collection is bounded to at most 20
items, and every challenge is `PUBLISHED`, `PUBLIC`, and serialized with the
same Challenge object shape returned by the challenges endpoints. Empty data is
represented by `[]`; `featured` is `null` when trending has no results.

The response is:

```json
{
  "featured": null,
  "trending": [],
  "categories": [],
  "new_challenges": [],
  "recommended": [],
  "legendary": [],
  "unexpected": [],
  "top_nerds": [],
  "recent_activity": []
}
```

`featured` is always the first item in the current `trending` ranking. Trending
uses recent participation activity, completion weight, and exponential time
decay over the last 30 days; it is not a newest or lifetime-popularity list.
New challenges require a non-null `published_at` and are newest first.
Categories include only active categories attached to at least one public,
published challenge, and `challenge_count` counts only those challenges.
Legendary uses the challenge's `legendary` flag. Unexpected is a randomized
public selection per request. Recommendations use the caller's completed and
active categories and difficulty history plus saved challenges; insufficient
history produces an empty list.

`top_nerds` contains up to 10 non-deleted, non-suspended, public users ranked by
completed public challenges from Monday 00:00:00 UTC through the request time.
Ties use latest completion time and then user ID. `completed_count` is weekly,
while `day_streak` is the persisted current streak. `recent_activity` contains
up to 10 supported public events, newest first, and only includes public users
and public, published challenges. Timestamps are ISO 8601 UTC.

### `GET /api/v1/discover/search?q={query}&type={type}&limit={limit}&offset={offset}`

This endpoint is public and searches server-side. `q` is trimmed and must have
at least two characters. `type` is `all`, `users`, or `challenges`; `limit`
defaults to 20 and must be 1-100; `offset` defaults to 0 and must not be
negative. Invalid values return FastAPI's standard `422` response.

Users are matched case-insensitively by username and display name. Challenges
are matched by title, short description, full description, and category name.
Exact matches sort before prefix matches, followed by relevance and stable
tie-breakers. Results include `total_users` and `total_challenges`, while
pagination is applied independently to the selected result collections.
Deleted, suspended, and private users plus draft, private, and otherwise
non-public challenges never appear.

Returns `404 Not Found` for a participation not owned by the caller and `409 Conflict` when its state cannot accept evidence.

## Skills

### `GET /api/v1/skills/me`

Requires authentication. Lists the current user's earned skills, newest first.

Response `200 OK`: an array of [User skill](#user-skill-object) objects.

## Object Definitions

### Challenge object

```json
{
  "id": "challenge-id",
  "title": "Build a personal knowledge system",
  "image_url": "https://example.com/knowledge-system.png",
  "resources": [
    {
      "id": "resource-id",
      "title": "Getting Started",
      "url": "https://example.com/guide",
      "resource_type": "LINK",
      "rationale": "Provides the foundation for the challenge.",
      "order_index": 0
    }
  ],
  "slug": "build-a-personal-knowledge-system-a1b2c3d4",
  "short_description": "Create a system for capturing and finding useful knowledge.",
  "full_description": "Define the workflow, choose tools, and create an initial set of notes.",
  "creator_id": "user-id",
  "difficulty_level": "BEGINNER",
  "aura_points": 1100,
  "status": "PUBLISHED",
  "visibility": "PUBLIC",
  "estimated_effort_min_minutes": 60,
  "estimated_effort_max_minutes": 180,
  "verification_type": "SELF_REPORTED",
  "created_at": "2026-09-05T12:00:00Z",
  "updated_at": "2026-09-05T12:00:00Z",
  "published_at": "2026-09-05T12:00:00Z",
  "is_daily_challenge": false,
  "daily_challenge_date": null,
  "daily_starts_at": null,
  "daily_ends_at": null,
  "daily_bonus_multiplier": null
}
```

### Participation object

```json
{
  "id": "participant-id",
  "challenge_id": "challenge-id",
  "user_id": "user-id",
  "status": "IN_PROGRESS",
  "completion_status": "NOT_COMPLETED",
  "verification_status": "NOT_REQUIRED",
  "started_at": "2026-09-05T12:00:00Z",
  "last_activity_at": "2026-09-05T12:00:00Z",
  "completed_at": null
}
```

### Evidence submission object

```json
{
  "id": "submission-id",
  "challenge_id": "challenge-id",
  "participant_id": "participant-id",
  "user_id": "user-id",
  "status": "PENDING",
  "explanation": "I completed the work and published the notes.",
  "submitted_at": "2026-09-05T12:00:00Z",
  "reviewed_at": null
}
```

### User skill object

```json
{
  "id": "skill-id",
  "user_id": "user-id",
  "source_challenge_id": "challenge-id",
  "skill_name": "Build a personal knowledge system",
  "verification_status": "VERIFIED",
  "earned_at": "2026-09-05T12:00:00Z"
}
```