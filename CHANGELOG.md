# Changelog

Changes that matter to people who run Spark. Dates are when the change reached `main`.

## Unreleased

### Boosts (sensitive, off by default)
- **Pay to boost a published Instagram or Facebook post** through Zernio Ads, from the new
  Settings → Boosts tab. Editors and owners ask; nothing is spent until an owner approves it by
  typing the amount.
- **Off unless two switches are on:** the install's `SPARK_ALLOW_BOOST` (or Settings → Connectors
  → Sensitive features) and the brand's own switch, which only an owner can flip, together with
  the Meta ad account and the caps: most for one boost and most in a month (approved, running
  and ended boosts count).
- **Each boost is a total budget with an end date,** so what it can spend is known up front.
  Zernio checks it with Meta first (a dry run that spends nothing); the real boost goes out once
  and is never sent again on its own. When Zernio does not confirm it, the boost says so and
  waits for a person to check.
- Anyone who can post can stop a running boost, even with the switches off. Spend, impressions,
  reach and clicks update hourly. `boost.requested` goes to webhooks and to chat (with
  `SPARK_CHAT_ON_APPROVAL`). Every request, approval, rejection and stop is in the activity log.
- No MCP tool and no agent can boost.

### Comment messages (sensitive, off by default)
- **A keyword comment on Instagram or Facebook can get one private message back,** sent as Meta's
  private reply through Zernio. Owners set them up in Settings → Inbox → Comment messages: a
  channel, keywords (as a whole word, anywhere in the comment, or the whole comment) and a
  message, where `{name}` becomes the commenter's first name. Links in it become tracked short
  links when the brand shortens links.
- **Off unless two switches are on:** the install's `SPARK_ALLOW_COMMENT_DM` (or Settings →
  Connectors → Sensitive features) and the brand's own switch, which only an owner can flip.
  Either one off stops every automation at once. Saving the brand's other settings never
  changes it.
- **Limits Spark checks before every message:** one message per comment ever; only comments
  that came in while the automation was on and are under 7 days old; one message per person a
  day per channel; the brand's guardrails; and at most `SPARK_COMMENT_DM_DAILY_CAP` (100) per
  channel in any 24 hours. Reaching the cap, or a message that breaks the guardrails, pauses the
  automation and sends `automation.paused` to webhooks and chat (`SPARK_CHAT_ON_AUTOMATION`).
- Every message, switch change and pause goes to the activity log; the section lists the latest
  ones. A message whose outcome is unknown (a timeout or a Zernio 5xx) is never sent again.

### Leads from posts
- **A contact now remembers the post it came from.** Contacts gain `source_kind` (bio, comment,
  dm, review or mention) and `source_post`; Audience → Contacts shows "Comment · post on acme"
  with a link to the post.
- **Inbox → Add to contacts** on any incoming comment or message. The email is filled in when
  the person wrote one in the thread; networks don't share addresses, so otherwise ask first.
- **The bio page knows which post a visitor came from.** Links to `/b/<brand>` in published posts
  now carry `?p=<id>`, and a Spark short link to the bio page carries the post on its way; a
  sign-up there is a lead from that post. A person who was already a contact keeps their first
  source.
- **`lead.captured`** goes to webhooks and, when `SPARK_CHAT_ON_LEAD` is on (it is by default), to
  chat, once per new lead.
- **Analytics** shows leads in the range next to link clicks, and top posts show their leads.
  Reports count leads too (from now on; older reports don't have them) and show the number when
  there were any.

### To do this week, in the Monday digest
- The weekly email now lists up to three things to do, after last week's numbers, each linked to the page
  where you do it, in this order of importance: reconnect channels Spark can't publish to (or
  soon won't), schedule the posts a weekly goal is still short of, plan a post for channels with
  nothing planned, make more of a standout post nobody followed up on, answer comments on new
  posts faster when under half got an answer within two hours, and post at the time that stands
  out most for a channel. One pick per kind; the section is left out when nothing needs doing.
- The week is the brand's own: where the digest arrives on Sunday evening, it looks at the week
  ahead.

### Checks before publishing
- **The composer now warns, without blocking,** about: images with no alt text (once for the
  post, with a "+ Alt" button on each image to write it there, by hand or with AI); more
  hashtags than a network rewards (Instagram 5, LinkedIn 3, X 2, Threads one topic tag, and so
  on); a post almost the same as one on the same channel in the 30 days before or after (links
  and punctuation aside); a second post on one channel too close to another (an hour apart, 15
  minutes on X, Bluesky and Mastodon, 30 on Threads); and an X post with a link, which X's API
  charges about 13 times more to publish.
- The spacing check uses the time a scheduled or "Publish now" post would go out; queued posts
  get their own free slot and are not checked.
- `POST /brands/{brand_id}/posts/validate` takes `when` and `post_id` and returns `general`, the
  warnings about the post as a whole. The `create_post` MCP tool returns the same warnings by
  channel handle, so an assistant can tell you about them.
- **Fixed:** generating an image from inside the composer also submitted the post, so with
  "Publish now" picked it went out. Forms in dialogs over the composer no longer submit it.

### Best times, done honestly
- **Analytics → Best times to post** now compares each channel with its own usual (the median
  engagement rate of its posts in the last 90 days) instead of ranking raw rates across every
  network. A weekday and hour is rated only once five posts went out then, a channel needs two
  rated times before one is called better, and when no time is at least 10% above the usual
  the card says so. Channels still learning are pointed at the brand's times.
- The `best_posting_times` MCP tool (and so the Janus assistant and the weekly plan) reads the
  same numbers, per channel and for the brand, with a note when nothing stands out.
- The "Best times" column in What works is gone: it ranked times on two posts. `by_slot` stays
  in the analytics API, and `best_times` there now lists the brand's rated times with
  `vs_usual` (`score` carries the same value for older clients).

### Reply early
- **Inbox**: comments on posts that went out in the last 24 hours come first in the open list,
  marked with how long ago the post went out, and "On new posts" shows only those. Today counts
  them on their own line.
- **Reply score** in the Inbox: of the comments that came in during a post's first 24 hours, the
  share answered within two hours, over the last 30 days, with the time half of the replies came
  within. Spam, archived comments and comments whose post time Spark does not know are left
  out, and there is no score below five comments.
- **A reply made on the network itself now counts.** When the brand's own answer to a comment
  comes in by webhook or sync, the comment is marked answered and leaves the open list. Before,
  it stayed open in Spark until someone resolved it by hand.
- **Reminder**: the first comment on a post under 24 hours old sends `inbox.reply_now` to
  webhooks and to chat, once per post. The chat message is on by default; switch it off in
  Settings → Connectors → Chat notifications ("The first comment on a post from the last 24
  hours") or with `SPARK_CHAT_ON_REPLY_NOW=false`.
- Upgrading adds one column (`inbox_items.post_at`). Comments already in the inbox get their
  post's time on the next inbox sync.

### Fixes from a review of the newest features
- **Client connect links**: a visit now saves only the network it connected (before, every
  channel in the brand's Zernio profile could be saved, and channels the team had switched off
  came back on). The public page shows its own wording for a short code, so a crafted link can
  no longer put text on it. The one-time link stays open until you press Done, and Copy says so
  when it fails.
- **Fetched URLs** (AI from a page, CSV media): shared address space (100.64.0.0/10, used by
  carrier NAT, Tailscale and some cloud metadata addresses) is refused like private addresses.
- **Goal alerts**: each brand is saved on its own before its email goes out, so one brand's
  failure can no longer make another brand's alert repeat every hour.
- **Evergreen**: a draft made from the Winners card no longer holds back the post's own
  comebacks; a deleted new-angle draft waits for the next round instead of returning the next
  morning; copies leave out channels that were switched off; one brand's failure no longer
  undoes the others.
- **Winners**: sharing to the same channel twice no longer makes a second draft.
- **Follower goals**: a saved date that has passed no longer blocks saving other channels, and
  "today" follows the brand's timezone.
- **Composer**: the evergreen "every N days" field can be cleared and retyped, a passed end date
  says so, and the row wraps on a phone.
- **Analytics**: top posts show their date in the brand's timezone, the week in review keeps
  its place while another week loads, and reading the newest numbers no longer scans every
  brand's metrics.

### Evergreen posts from a new angle
- An evergreen post can **end**: after its date it stops coming back.
- **New angle each time** (when an AI key is set): the AI writes each comeback of an evergreen
  post again, with a different hook and example. Because nobody has read the new text, it waits
  as a draft with a suggested time instead of being scheduled. Without an AI key, or when the AI
  fails, the copy keeps the same text and is scheduled as before.
- Migration `e85f9012a345` adds `posts.evergreen_until`, `posts.evergreen_rewrite` and
  `posts.evergreen_last_at`.

### Winners
- **Winners** on Analytics: posts from the last 30 days in the top tenth of their own channel's
  engagement rate, at 1.5 times the channel's usual rate or more. A channel is rated from ten
  posts with numbers in the last 90 days; posts seen by fewer than 20 people are left out.
- Two offers for each: **New angle** has the AI write the idea again for the same channel, and
  **Post to other channels** copies it to the active channels it missed. Both make a draft and
  open it; nothing is scheduled until a person does it. The drafts show under the winner.

### Week in review
- **Week in review** on Analytics: last week's posts (or any earlier week) against their
  channel's own usual, the middle result of its posts in the 90 days before (from five posts
  on), not industry averages. Each post is above, usual or below, with plain findings: the best
  and quietest post, formats and content pillars that beat or trailed the usual, and the volume
  against the week before.
- The weekly plan run now gets those findings, so the next plan leans into what worked.

### Follower goals
- **Follower goals** on Analytics: a target per channel and, optionally, a date. Spark draws a
  straight line through the channel's own daily follower counts (the last 60 days, from two
  weeks of counts on) and says whether it is on track, when the target is reached at this pace,
  the count expected on the date, and what a week needs when it is behind.
- Next to it, the channel's last twelve weeks: average follower gain in weeks with more posts
  against the other weeks, with how many weeks each rests on (from six weeks of history).

### Posting goals
- **Weekly goals per channel** on Today: how many posts a channel should get each week (Monday
  to Sunday in the brand's timezone), this week's published and planned posts, how many are
  still needed, the weeks in a row the goal was met and the last eight weeks at a glance.
  "Plan" opens the composer for that channel. A changed goal starts its streak again.
- From Thursday morning, Today lists channels short of their goal and owners and editors get
  one email per brand that week (Preferences: "A channel is short of its weekly goal").

**Before you upgrade:** migrations add seven nullable columns; they run when the container
starts.

### Client connect links and a wider CSV import
- **Connect links**: on **Channels**, an owner makes a link (for chosen networks or any, for 1 to
  30 days) that a client opens without a Spark account to connect or reconnect their own
  channels through Zernio. Channels land only in that brand; owners get an email, and the
  activity log says what happened. Links are shown once and can be revoked.
- When Zernio refuses a connect because of the plan (for example the free tier's account
  limit), Spark now shows Zernio's reason to the team instead of "plan limit reached".
- **CSV import** takes `media` (library file names or public links, downloaded into the
  library), `first_comment` and `post_type`. A row whose media can't be used stays a draft; a
  channel without the chosen post type gets a plain post. Each row says what was changed.

### Agency tools
- **All clients** (`/overview`): every brand you work on with failed posts, channels to reconnect, approvals waiting or past due, replies waiting and empty days in the next week, the most urgent first.
- **Approval deadlines**: a brand can ask for approval some hours before a post's time. Approvers get one reminder before it; after it the post keeps waiting or goes back to drafts and its author is told. A deadline never publishes a post.
- **Copy setup**: start a new brand from another brand's voice, pillars, posting times, guardrails, saved replies, templates and hashtag groups, or copy them later from Settings.
- Fixed a type error that failed the frontend CI check on the last release.

**Before you upgrade:** nothing to do. Scheduled reports go out through the email settings you
already have; check **Settings → Connectors → Email** sends real mail first.

- Scheduled reports: weekly (the last Monday to Sunday) or monthly (the last month), made at an
  hour of the brand's day and emailed to up to 20 addresses, with an optional AI summary. The
  people receiving them need no Spark account.
- Share a report: a link that opens the report without an account, for 7 to 365 days, listed
  on the report with when it was last opened, and revoked with one click. Deleting a report
  ends its links.
- Reports now show what was seen (impressions, views or reach), reach, views and saves, link
  clicks per post, follower change per channel, and the typical time to reply in the inbox.

## 2026-11-14: data foundations

**Before you upgrade:** nothing breaks. To get fresh numbers about an hour after Zernio syncs
them, open **Settings → Connectors → Zernio** and press **Refresh registration** once, so
Zernio also sends the `analytics.synced` event.

- Analytics keeps reach, views and saves apart, where the network reports them. Saves are no
  longer counted as shares; older posts are marked. The engagement rate divides by
  impressions, else views, else reach, the same way for every network.
- One reading per post per day, so the chart can show each day's gain, not only totals by
  publish day.
- Zernio analytics costs fewer calls: new posts are read hourly, older ones daily or every
  third day, with a cap per run (`SPARK_METRICS_MAX_CALLS_PER_RUN`). When Zernio says to slow
  down, Spark waits; when the plan has no Analytics add-on, Analytics says so.
- "What works" on Analytics: results by format, by content pillar and by hour and weekday per
  channel, each with how many posts it rests on.
- Short links in posts now show which post and channel each click came from, and add the
  channel and the post to the UTM tags.
- Link tracker: choose the back-half (`/l/autumn-sale`), fill in UTM source, medium,
  campaign, content and term with a preview, set an expiry date, download a QR code, and see
  clicks per day, channel, post and referrer. Link previews and bots are not counted, and no
  IP addresses are kept.
- Campaign results: posts, reach, engagement and link clicks per campaign, with a CSV export.

## 2026-11-14: reliability and setup

- A setup checklist on **Today** for owners: Zernio key, webhooks, channels, posting times,
  first post, email, public address, secret key, worker and two-factor, each with a link to fix
  it.
- `SPARK_SETUP_TOKEN`: when set, creating the first owner asks for it.
- New guides in `docs/`: install, configuration, connectors, upgrading and troubleshooting;
  a complete `.env.example` and a `docker-compose.example.yml` for any server.
- Fix: creating the first brand on a new install showed "Something went wrong" instead of
  Channels.
- Channel health: Spark checks every channel each hour and tells the team once by email, chat
  and webhook when one needs reconnecting, or 7, 3 and 1 days before its access ends. New
  webhook events `channel.reconnect_needed`, `channel.expiring` and `channel.recovered`.
- Publishing health on the Sent and Failed views: success rate, failures by channel and
  reason, the next post per channel.
- A post retried after a timeout can no longer go out twice.
- Per-channel settings for Pinterest boards, Reddit subreddits, and TikTok and YouTube privacy.
- `/healthz` reports the database, Redis, when the worker last checked in, and the version.
- Fixes: inbox likes, discarding a prepared reply, PDF uploads, marking inbox items read at the
  network, drafts counted twice on Today, the link field not shortened, and the composer
  offering to resume the post being typed.
