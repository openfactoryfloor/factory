# The two sites

Open Factory Floor has two small websites, both built from this repository and served from AWS: files in a private S3 bucket, delivered by CloudFront.

- **openfactoryfloor.org** is the open-source home: what the factory is, how it works, how to set it up yourself for free, every guide in this `docs/` folder (each made into a page, so there is one copy to keep right), and how to contribute.
- **openfactoryfloor.com** is the commercial side. For now it is one page saying hosted floors are coming, with a form to register interest, and a page saying exactly what happens to what is typed in it.

Both are plain HTML, one small stylesheet, two fonts (Geist and Geist Mono, with their licence), six station icons, a picture of the floor on each home page (on the .org, a short silent clip of it too, for whoever has not asked for less motion) and, on the .com only, one small script for the form. Nothing is loaded from anybody else's servers, and there are no cookies, no analytics scripts and no trackers in the pages. What is kept is CloudFront's log of each request, for about 90 days, once [the access logs](#the-access-logs) are switched on. How they look, and the rules for changing that, are in [the look of the sites](DESIGN.md).

## What is where

| Path | What it is |
|---|---|
| [`site/build.py`](../site/build.py) | Builds both sites into `site/out/org/` and `site/out/com/` (not kept in git) |
| [`site/src/`](../site/src) | The words of each page (`org-*.html`, `com-*.html`), the stylesheet, the icon and the form's script |
| [`site/src/fonts/`](../site/src/fonts) | The two fonts, Geist and Geist Mono, and their licence (`OFL.txt`, published beside them as `/fonts/OFL.txt`) |
| [`site/src/art/`](../site/src/art) | The six station icons, one file each, from the Phosphor set (its MIT licence notice is beside them): [replacing one](DESIGN.md#replacing-a-station-icon) is replacing its file |
| [`site/src/pictures/`](../site/src/pictures) | The pictures of the floor: screenshots of the factory app in its Transit theme, light and dark, drawing a made-up factory ([below](#the-pictures-of-the-floor)) |
| [`site/pictures.py`](../site/pictures.py) | Makes those pictures again |
| [`site/src/clips/`](../site/src/clips) | The clip of the floor on the .org: a recording of the app replaying the same made-up factory's morning, as an MP4 and a WebM ([below](#the-clip-of-the-floor)) |
| [`site/clip.py`](../site/clip.py) | Makes the clip again (needs ffmpeg) |
| [`site/markup.py`](../site/markup.py) | Turns the guides' Markdown into HTML |
| [`hosting/contact/handler.py`](../hosting/contact/handler.py) | The form's backend: a small AWS Lambda function that sends one email through Amazon SES |
| [`hosting/aws_site.py`](../hosting/aws_site.py) | Makes, publishes and removes the sites, their access logs and the form's backend on AWS |
| [`.github/workflows/site.yml`](../.github/workflows/site.yml) | Builds, checks and publishes both sites when `main` changes |
| [`tests/test_site.py`](../tests/test_site.py), [`tests/test_contact.py`](../tests/test_contact.py), [`tests/test_hosting_site.py`](../tests/test_hosting_site.py) | Their tests |

## Building and looking at them

```
python3 site/build.py
python3 -m http.server 8800 --bind 127.0.0.1 --directory site/out/org
```

Then open `http://127.0.0.1:8800/`. For the .com, serve `site/out/com` on another port. The builder needs only Python's standard library.

The builder stops, and says why, at a link that leads nowhere: to a guide that is not there, to a heading a guide does not have, to a file that is not in the repository, or between pages of the sites. A link from one guide to another becomes a link to that guide's page; a link to any other file becomes a link to it on GitHub. `docs/EARLY_REVIEW_HISTORY.md` is a record, not a guide, and is left off. The same files in always give the same bytes out.

A new guide in `docs/` becomes a page by itself. It is listed on the guides page under the heading it is given in `GROUPS` in `site/build.py`, or under "More" until it is given one. It is listed in `llms.txt` (below) in the same place, by itself too.

## For AI agents

The .org is made to be read by an agent as easily as by a person, following the [llms.txt](https://llmstxt.org) convention. Everything here is made by `site/build.py` from the same files as the pages, so it cannot drift from them.

- **`/llms.txt`**: what Open Factory Floor is, what it needs and how to start (the readiness check, then the setup guide), then every guide, grouped as on the guides page, and the site's other pages, each a link to its Markdown version with one line saying what it is. The guides' lines are the same words as on the guides page (`Guides.describe`: the start of the guide's first paragraph), the other pages' their own `description`. The opening words are `SUMMARY` and `llms_txt` in `site/build.py`: keep them true of what the guides say.
- **`/llms-full.txt`**: every guide's Markdown version, joined in the same order, each after a line of dashes, its name and group, its page's address, its Markdown's address and its file in the repository. One fetch gives everything (about 700 KB today). A test stops at 1.5 MB; past that, split it, by group, into files that `llms.txt` names.
- **A Markdown version of every page**, at the page's address without its last slash, and `.md`: `/guides/setup/` is `/guides/setup.md`, `/get-started/` is `/get-started.md`, `/guides/` is `/guides.md`, and the home page is `/index.md`. The 404 page has none, and neither has the .com.
  - A guide's is the guide's own file, every character as it is in the repository except the address of each link, which is written as for its page and checked the same way, but whole and to the Markdown versions: a link to another guide (or a heading in one) becomes `https://openfactoryfloor.org/guides/NAME.md` (with the heading's id), a link to a place on the same page becomes that file with the place's id, and a link to any other file of the repository becomes a link to it on GitHub. The builder finds the links as the HTML is made from them, never inside code, and stops if the two do not find exactly the same links.
  - A hand-written page's (home, get started, guides, contribute) is made from its own words as the site serves them, by `markup.Text`: headings, paragraphs, lists, links, bold, code and pictures, leaving out only what is for the eye (anything `aria-hidden`, the clip, whose still and caption stay, and the station icons). It stops at any tag it does not know, so a page can never grow something its Markdown version silently drops. That is cheaper and safer than a second copy of each page kept by hand.
- **Where to find them.** Every page with a Markdown version names it in its `<head>` (`<link rel="alternate" type="text/markdown" href="…">`); the footer of every .org page says "For AI agents: llms.txt"; `robots.txt` names it in a comment and blocks nothing; and the README points to it near the top. The sitemap lists only the pages: the Markdown versions are the same words as the pages, and listing them would only offer search engines a second copy of each.
- **The .com** has a short `/llms.txt` of its own: what the site is (hosted floors are coming, and a form to register interest), the way to the .org's `llms.txt`, and its two pages, with their own descriptions.

The builder checks every link in every Markdown version and `llms` file as it checks the pages: each must lead to a file of the site, and to a heading that is there when it names one.

## The pictures of the floor

Each home page shows a real screenshot of the factory app's floor in its [Transit theme](APP.md#the-transit-floor): the .org the light one, at the top of the home page under the opening words (as the poster of the clip below), and the .com the dark one, as what a hosted floor looks like. The project, its changes and everyone in them are made up (`your-org/web-app`), and each caption says so. They are two PNGs in `site/src/pictures/`, made at twice the size they are shown so they stay sharp on high-density screens; each page shows one with `{{picture:NAME}}` and links it full size with `{{full:NAME}}`, and the words that say what each shows are in `PICTURES` in `site/build.py`. The builder refuses a picture it does not know, one of odd width or height, and a PNG that carries anything beside the picture itself (words, dates, places, other data).

When the drawing changes, make them again, from your copy of the repository with its environment (the setup guide makes it):

```
.venv/bin/python site/pictures.py
```

It serves the app's own page, as the app puts the Transit theme on it, on `127.0.0.1` (port 8805, or `--port`), answering its questions with the made-up factory written in the script, and has Google Chrome or Chromium (found by itself, or `--chrome PATH`), with no window and a profile it throws away, photograph the map and the playback bar at 1440 wide, once light and once dark, with motion stilled. It fetches nothing from anywhere else. Look at both files, check each is still under about 300 KB, change the words in `PICTURES` if the pictures now show something else, and commit them.

## The clip of the floor

At the top of the .org home, under the opening words, the light picture of the floor is also the poster of a clip, the first thing a visitor sees of the product: about fourteen seconds of the app's own page, recorded, replaying the made-up factory's morning at the playback bar's "fast" speed, round and round, with no sound. It starts on the floor as it is now (the still), goes back to nine o'clock and plays: changes ride along the main line through the tests and the review, one is sent back and goes round the dashed rework loop, one drops into the bin, a change is held at the website line's gate for a person and then let through, releases ride out to Live, and the api line's gate is left holding, as it is now. Then "Now", and it is back where it began.

Because it is at the top, a browser that plays it fetches it as the page loads (one that plays by itself does so whatever `preload` says): about 430 KB as AV1, or 585 KB as H.264. The poster, the still, is named in the page itself and shows at once in its place, and the box has its width and height from the start, so nothing on the page moves when the clip begins.

The page shows it with `{{clip:NAME}}`, without a script: a `<video>` that plays by itself, muted, looping, inline, with no controls, the still as its poster and the words in `CLIPS` in `site/build.py` as its name for whoever cannot see it; and the still itself after it. The stylesheet shows the clip only under `prefers-reduced-motion: no-preference`, and the still (and the caption's words for a still) to everybody else. Each of the clip's sources says the same in its `media`, so where the clip is not shown it is never fetched or played; without that, Chrome fetches the whole of a hidden clip that is set to play by itself. A browser that cannot or will not play it shows the poster. "See it full size" opens the still.

There are two files of it in `site/src/clips/`: a WebM (AV1), offered first because it is smaller for the same look, and an MP4 (H.264, High profile, level 5.1, 4:2:0, its index first), which every browser plays. Each `<source>` says its codec exactly, so a browser that cannot play AV1 goes straight to the MP4. Both are drawn at twice the size they are shown, like the pictures. The builder publishes them only on the site that shows them, with a fingerprint in their names, and refuses a clip it does not know (each is named in `CLIPS`), one without an MP4 or without a picture of its name to be its poster, one bigger than 1,000,000 bytes, one that is not the shape of its poster, and one that is not plainly what its name says. It reads each file's own structure: an MP4 must start as one, have its index before its pictures, one track, of pictures (no sound), in H.264, and no box of words about the file (`udta`, `meta`), no date in it, and not x264's message of its version and settings; a WebM must say it is a WebM, have one track, of pictures, in AV1 or VP9, no date or title, no chapters or attachments, and no tags but how long it lasts (which ffmpeg always writes). What it cannot check by reading the file's structure: what the pictures show, and anything hidden in the coded pictures themselves beyond x264's message.

When the drawing changes, make it again, from your copy of the repository with its environment, with [ffmpeg](https://ffmpeg.org) installed (with libx264 and libsvtav1):

```
.venv/bin/python site/clip.py
```

It serves the same page and the same made-up factory as `site/pictures.py` (port 8806, or `--port`), with the history told so that the morning shows all of the above, and drives Chrome (no window, a profile it throws away) over a pipe, not a port. Nothing is recorded in real time: the page is given a clock that only the script moves, a thirtieth of a second for each frame, so the same page gives the same frames however busy the machine is; and the clip is a whole number of rounds of the lines' moving dots, so it loops without a jump. While the history is shown, the page's header is a line shorter; the frame moves the page by as much, as a camera would, so that the floor stays still. ffmpeg (found by itself, or `--ffmpeg`) makes the two files, with nothing in them about where, when or with what they were made, and the script checks each as the builder does. It takes two or three minutes. Without ffmpeg it stops at once and says so; the still pictures never need it. Look at the clip (`--frames DIR` keeps its frames), check each file is still well under 1 MB, change the words in `CLIPS` if it now shows something else, and commit both.

## How they are published

Once, by hand, with AWS credentials for the account (`AWS_PROFILE`, and `AWS_REGION` for where the buckets and the form live):

```
python3 hosting/aws_site.py create org --domain openfactoryfloor.org --zone ZONE_ID --www
python3 hosting/aws_site.py create com --domain openfactoryfloor.com --zone ZONE_ID --www
python3 hosting/aws_site.py publisher org --repo openfactoryfloor/factory
python3 hosting/aws_site.py publisher com --repo openfactoryfloor/factory
```

`create` makes a private bucket, a certificate proved by a DNS record in the Route 53 zone you name, a CloudFront distribution that alone may read the bucket, and the DNS records for the name and `www.`. It waits for the certificate (usually a few minutes); stopped anywhere, it carries on when run again. Add `--plan` to `create`, `publish`, `contact`, `recipient`, `publisher` or `logs` to see every command a first run would send, without asking AWS anything.

The pages are served over HTTPS only (plain http is sent to https), TLS 1.2 or later, HTTP/2 and HTTP/3, compressed, with HSTS, `nosniff`, no framing, a referrer policy and a strict Content-Security-Policy that lets a page load only the site's own stylesheet, script, pictures and fonts, and on the .org its own clip (`media-src 'self'`, there alone). `/guides/setup/` is served from `guides/setup/index.html`, an address without its last slash is sent to the one with it, and `www.` is sent to the bare name.

**After a change to the headers.** The headers live in the site's CloudFront response headers policy, which `create` makes; `publish` never touches it. So when this tool's headers change, run `create` once more for each existing site, with the same arguments it was made with (`--plan` first shows what it would send). On a site that is already there it makes nothing new: each part that is already as this tool makes it is left alone (and one that is not is put back), and the response headers policy, which now differs, is rewritten in place (`update-response-headers-policy`, saying "Rewrote the site's response headers as this tool makes them.") when it differs; the distribution keeps the same policy, so the new headers reach readers as CloudFront spreads the change, with nothing to publish again. Version 0.82.0 is such a change: it adds `font-src 'self'` so the sites may load their own fonts. Until `create` has been run again, a site still sends the old policy, browsers refuse the fonts, and the pages simply show in the reader's system fonts. Version 0.92.2 is another: it adds `media-src 'self'` to the .org's policy (and only the .org's), so the home page may play its own clip. Run `create org …` again once it is on `main`. Until then the .org still sends the old policy, browsers refuse the clip, and the page shows its poster, the still picture, in its place: nothing breaks, it just does not move.

`publisher` makes the role GitHub Actions takes to publish one site: it may be taken only by a workflow running on this repository's `main` branch, and may only list, put and delete files in that site's bucket and refresh that site's distribution. It needs the account's OpenID Connect provider for GitHub; if there is none it says the one command that adds it, or `--make-provider` adds it. Run again, it brings the role's trust up to what was asked and says so, or changes nothing if it already matches.

If the workflow is refused with "Not authorized to perform sts:AssumeRoleWithWebIdentity", the repository uses GitHub's subject that carries numeric ids for its owner and its name. Find it with `gh api repos/OWNER/REPO/actions/oidc/customization/sub`, and pass the `sub_claim_prefix` it gives as `--subject-prefix`, such as `--subject-prefix repo:openfactoryfloor@365155074/factory@1474493726`. The tool checks that it names the same repository as `--repo`, and asks GitHub nothing itself.

`publisher` prints the repository variables to set (none is secret): `SITE_REGION`, and for each site `SITE_ORG_ROLE`, `SITE_ORG_BUCKET`, `SITE_ORG_DISTRIBUTION` (and the same with `COM`). From then on every push to `main` that changes `docs/`, `site/` or `README.md` builds both sites, runs their tests, and publishes each site whose variables are set. It can also be run by hand from the Actions tab. It never runs on a pull request.

To publish from your own machine instead: `python3 site/build.py`, then `python3 hosting/aws_site.py publish org --from site/out/org`. Only the files that changed are sent. Given `--bucket`, it writes only to the site's own bucket (`factory-site-NAME-ACCOUNT`, tagged as that site's), and refuses any other before anything is written or removed. Files whose names carry a fingerprint (the stylesheet, the script, the fonts, the station icons, the pictures of the floor and the clip) may be cached for a year; everything else for five minutes, the Markdown versions and the `llms` files among them. Each file is served as its kind: a page as HTML, `llms.txt` as `text/plain; charset=utf-8`, a Markdown version as `text/markdown; charset=utf-8`. With `nosniff`, a browser shows a `.txt` file as text; most show a `.md` file as text too, and some offer to save it instead, which is no matter to the agents it is for. The CloudFront function leaves an address whose last part has a dot alone, so `/guides/setup.md` and `/llms.txt` are served as they are, and the Content-Security-Policy needs nothing for them, since they load nothing.

## The interest form

The form on the .com posts what is typed, as JSON, to its own site: `POST /api/contact`. CloudFront sends that one path, uncached, to a small function (`hosting/contact/handler.py`) at a function URL, adding a header, `x-origin-secret`, that only CloudFront and the function know. The function checks what was typed and sends it as one plain-text email through Amazon SES to the recipient, with Reply-To set to the sender's address, so answering is just replying. Because the page and the form are on the same site, there is no cross-site request: the Content-Security-Policy allows `connect-src 'self'` and nothing more.

It is made, once the .com itself has been made, with:

```
python3 hosting/aws_site.py contact com --zone ZONE_ID
```

That makes the SES identity for the site's domain (Easy DKIM: its three DKIM records are written to the zone, and it waits a while for SES to see them), a small DynamoDB table of counters, the function, its role, its log and its function URL, and adds the origin and the `/api/contact` behaviour to the site's distribution. The behaviour sends on every header the browser sent except `Host` (AWS's managed origin request policy "AllViewerExceptHostHeader"), so the function sees the page's `Origin` and `Content-Type`; a function URL refuses a `Host` that is not its own. The email is sent from `contact@` the site's domain, in the region you run it in (the account is expected to be out of the SES sandbox there; the tool checks, and says what to do if it is not, since in the sandbox mail to an unverified address is refused).

It does not set who receives the messages. It ends by printing the one command that does:

```
python3 hosting/aws_site.py recipient com
```

which asks for the address and reads it from standard input, never from an argument (so it is never in your shell's history), checks it looks like an address, adds it to the function's settings keeping all the others, and says only "recipient set". `python3 hosting/aws_site.py list` says whether each site's form has a recipient, yes or no, and never who. **The recipient's address lives only in the function's settings.** It is not in this repository or either site, and nobody else is ever told it. Until it is set the form answers that it cannot take messages, and the page says the message could not be sent.

**The cap.** The form sends at most 20 emails an hour and 100 a day, whoever sends them. `contact com --zone ZONE_ID --per-hour N --per-day N` changes that, and a later `contact` without them keeps what was set. Before sending, the function adds one to this hour's and this day's counter in its table, each only while it is under its cap; when either is full it answers 429 ("Too many messages just now. Please try again later.") and sends nothing. Only a request that came through the site, is well formed and passed the hidden field and the timer is counted, so rubbish does not use up the allowance; one that is counted and then fails to send stays counted. If DynamoDB cannot be asked, the form fails closed: 503, and nothing is sent. The counters lapse by themselves (DynamoDB's time to live). So the most the form can put in the mailbox, or take from the account's SES allowance, is the cap. What it cannot do is tell a flood from real people: a flood that uses up the hour's allowance means real people are told to try later until the hour (or the day) has passed.

**The origin secret.** The tool makes a long random value (`secrets.token_urlsafe(48)`) and puts it in two places only: the function's settings and the distribution's origin header. It never prints it, never writes it to a file, and never shows it in `--plan`; a later run reads it back from the function so that the two stay the same. Anybody who may read the function's or the distribution's configuration in the AWS account can read it. It only stops people going round CloudFront to the function's own address; it is not a password to anything else. A stronger way is known and left for later: CloudFront can sign its requests to the function URL with an origin access control, and the URL can then be closed to everybody else.

What the function does:

- It refuses, with 403, anything without the right `x-origin-secret` (compared in constant time) or with an `Origin` that is not the site's own (`https://DOMAIN` or `https://www.DOMAIN`), with 415 anything not sent as `Content-Type: application/json`, and takes POST only, a JSON object only, at most 20,000 bytes.
- A hidden field a person never sees (`website`, which programs fill in), or less than two and a half seconds on the page, gets the answer "sent" and nothing is sent.
- Name (120 characters), email address (200, of a plausible shape) and message (5,000) are needed; project or organisation (200) is not. Line breaks and tabs are taken out of every one-line field, so nothing typed can reach an email header. The subject is "Website enquiry: NAME".
- It answers in small JSON of its own words, never cached, and never repeats what was sent. Its log says only that a message of so many bytes was sent, or why one was not: never a message, never an address.
- It sends no more than the cap (above). At most three copies run at once, for at most ten seconds each (256 MB), which bounds what the function itself can cost. Its log is kept 90 days.

Its role may write its own log, update items in its own table of counters (`dynamodb:UpdateItem` on that one table), and send email from the domain's SES identity as `contact@` the site's domain (`ses:SendEmail` on `arn:aws:ses:REGION:ACCOUNT:identity/DOMAIN`, with the condition `ses:FromAddress`), and nothing else.

## The access logs

Each site can keep CloudFront's log of every request made to it, to see how much the sites are read, which pages, and which programs fetch them (search engines and AI agents among them), and to keep the sites working and spot abuse. It is switched on, once for each site, with:

```
python3 hosting/aws_site.py logs org
python3 hosting/aws_site.py logs com
```

**On an existing site, in this order.** The .com's privacy page (`site/src/com-privacy.html`) says what is logged and for how long, and it must never say less than is kept. So the page's words go first: merge the change that brings them, and let the workflow publish it (or `publish com` by hand). Only then run `logs` for each site. For a little while the page says logs are kept before they are; never the other way round.

**What is kept.** One line for each request, as a JSON object: CloudFront's standard fields, in its own order, all but one. That is the date and time, the edge location that served it, the visitor's IP address (and any `X-Forwarded-For` it came with) and port, the method, the host, the address asked for and its query string, the result and how CloudFront answered, the size of the request and the answer, the time taken, the page that linked there (`Referer`), the browser or program's own description of itself (`User-Agent`), the TLS version and cipher, the content type and range. The one left out is `cs(Cookie)`: the sites set no cookies, none is ever logged, and the distribution's own cookie logging stays off (`create` puts it back off if it is turned on by hand). The query string is logged because CloudFront logs it as part of the address; the sites take nothing personal in one (the form sends by `POST`, never in the address).

**Where.** In a second private bucket for each site, `factory-site-NAME-logs-ACCOUNT`, in the same region as the site's own: no public access of any kind, encrypted (SSE-S3), ACLs off, nothing over plain http, tagged as the site's. The files are under `AWSLogs/ACCOUNT/CloudFront/DISTRIBUTION-ID/YYYY/MM/DD/HH/`. CloudFront delivers them through CloudWatch Logs' log delivery ("standard logging (v2)"): a delivery source for the distribution (`factory-site-NAME`), a delivery destination for the bucket (`factory-site-NAME-logs`) and a delivery joining them, all in us-east-1, where CloudFront's must be, whatever region the bucket is in. The older way, set in the distribution itself, needs the bucket's ACLs on; this way does not, and lets the tool choose the fields and the path.

**For how long.** 90 days unless `--days N` says otherwise (1 to 400). Each log is due for removal that many days after it was written, and S3 removes it by itself: S3 counts from the midnight (UTC) after the day it was written, and its removal can lag, usually by up to a day or so, so "about 90 days" is what the privacy page says (any upload left unfinished is removed after a day). A later `logs` without `--days` keeps what was set. If you keep them for another length, change the privacy page first: a test holds the page's number to the tool's default, `LOG_DAYS` in `hosting/aws_site.py`, and `logs` reminds you when you choose another.

**Who can read them.** Only whoever holds the account's own credentials. The bucket's policy lets CloudWatch Logs' delivery service add log files under `AWSLogs/ACCOUNT/`, for this account's deliveries only, and gives nobody leave to read. The publishing role is given nothing of the logs' bucket, and nothing else in this repository reads them.

**Reading them**, with the account's credentials:

```
aws s3 ls s3://factory-site-org-logs-ACCOUNT/AWSLogs/ACCOUNT/CloudFront/ --recursive
aws s3 cp s3://factory-site-org-logs-ACCOUNT/AWSLogs/ACCOUNT/CloudFront/DISTRIBUTION-ID/2026/12/07/ ./logs/ --recursive
```

A file whose name ends `.gz` is compressed: `gunzip` it, or read it with `zcat`. Each line is one request, so `grep` for a crawler's name finds its visits.

**Turning them off.** `logs org --off` removes the delivery, its source and its destination: CloudFront keeps no new logs from then on (it may take a few minutes to stop). The logs already kept stay in the bucket until each lapses, or until `delete` removes the bucket with every log in it. `logs org` switches them on again.

Run again, `logs` makes nothing new: it writes the bucket's settings again as this tool makes them, and puts the delivery's fields and path back if they were changed by hand (AWS says such a change takes effect within 12 hours). It stops, changing nothing, at a bucket, delivery source, destination or delivery of these names that is not its own. `list` says, for each site, whether its logs are on and for how long they are kept.

## The terms of use and the privacy notice

The .com has two pages that say who provides the hosted service: its terms of use (`site/src/com-terms.html`, at `/terms/`) and its privacy notice (`site/src/com-privacy.html`, at `/privacy/`, which also covers the form and both sites' logs). Every page of both sites links to both from its footer. Each says `legal: yes` in its first lines.

**Who provides the service is written once**, in `PROVIDER` in `site/build.py`: the legal name, where the company is registered, its company number, its registered address, and the date the pages take effect. A page says `{{provider:KEY}}` where one goes. **Where the hosted service's parts keep things** (the AWS regions of the sites, the form and the factory floor, how long the factory floor's log keeps its lines, and who provides the business email the form's messages are received in) is written beside it, in `HOSTED_AT`, as read from the live deployment, where a page says `{{where:KEY}}`. **While any value of either still begins `TO BE FILLED`, both pages are built as drafts**: a notice at the top says "DRAFT: not yet in force", they are not indexed and are left out of the sitemap, and the build says so when it ends. Fill in every value, and take `TO BE FILLED` off each, to make them final. `PROVIDER` filled in part stops the build. A change to what the hosted service keeps or does changes these pages first.

## What it costs

In plain words, for two small sites like these:

- **S3 and CloudFront:** pennies a month. A few hundred kilobytes stored, and CloudFront's charges for requests and data, which at this size come to a few pence. The first thousand invalidations a month are free, and a publish makes one.
- **The certificates:** nothing. Certificates from AWS Certificate Manager used with CloudFront are free.
- **DNS:** the Route 53 zone you already have. Lookups of alias records that point at CloudFront are not charged for.
- **The form:** nothing while nobody uses it. A Lambda function and an on-demand DynamoDB table cost nothing standing still, and each message costs a tiny fraction of a penny in Lambda, DynamoDB and SES.
- **The access logs:** pennies a month at this size: S3's charges for storing a few months of small log files and for the requests that write them, and whatever AWS charges for delivering them. CloudFront itself charges nothing for logging; AWS's guides differ on whether CloudWatch Logs charges for delivering to S3, so read its price page for "vended logs". Each log is removed after about 90 days, so what is stored does not grow past that.
- **GitHub Actions:** a minute or two of a runner for each change to the guides.

Check AWS's prices for your region; none of this is a quote.

## Undoing each thing

| To undo | Do this |
|---|---|
| A publish | Revert the change on `main` (the workflow publishes the reverted pages), or build an older commit and `publish` it by hand. The bucket also keeps older copies of every file for 30 days |
| The workflow publishing | Delete the site's three repository variables: its step is then skipped. Or disable the workflow in the Actions tab |
| The access logs | `logs NAME --off`: no new logs are kept. Those already kept stay until each lapses (about 90 days, or what `--days` set), or `delete` removes them with the site |
| Who receives the form's messages | Run `recipient com` again with another address. To stop all mail, remove the `RECIPIENT` setting from the function in the Lambda console: the form then answers that it cannot take messages |
| A whole site | `python3 hosting/aws_site.py delete org` says what it would remove, and removes nothing. `delete org --yes --zone ZONE_ID` removes the DNS records that point at it, the distribution (switched off first, which takes CloudFront a while: run it again if it says so), the CloudFront function, header policy and origin access control, the certificate, the bucket and every file in it, the form's function, role and table of counters, the publishing role, the access logs' delivery (first, so no new logs arrive), and the logs' bucket with every log in it (copy any you want to keep first: once the bucket is gone they cannot be read again). Without `--yes` it says all this, the logs' bucket by name. It refuses unless every part is its own |
| What `delete` leaves | The form's log group (`aws logs delete-log-group --log-group-name /aws/lambda/factory-site-NAME-contact`), the SES identity for the domain and its three DKIM records (other mail from the domain may rely on them: `aws sesv2 delete-email-identity --email-identity DOMAIN`), the DNS record that proved the domain for the certificate (a CNAME whose name starts with an underscore), and GitHub's OpenID Connect provider, which other roles in the account may trust. It leaves nothing of the access logs: their delivery, their bucket and every log in it go with the site |

Everything the tool makes is named `factory-site-NAME…` and tagged `project=factory` and `factory-site=NAME` (or, where AWS allows no tags, says so in its description), so it can always be found and told apart from anything else in the account.
