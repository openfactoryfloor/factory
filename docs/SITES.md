# The two sites

Open Factory Floor has two small websites, both built from this repository and served from AWS: files in a private S3 bucket, delivered by CloudFront.

- **openfactoryfloor.org** is the open-source home: what the factory is, how it works, how to set it up yourself for free, every guide in this `docs/` folder (each made into a page, so there is one copy to keep right), and how to contribute.
- **openfactoryfloor.com** is the commercial side. For now it is one page saying hosted floors are coming, with a form to register interest, and a page saying exactly what happens to what is typed in it.

Both are plain HTML, one small stylesheet and, on the .com only, one small script for the form. Nothing is loaded from anybody else's servers, and there are no cookies and no trackers.

## What is where

| Path | What it is |
|---|---|
| [`site/build.py`](../site/build.py) | Builds both sites into `site/out/org/` and `site/out/com/` (not kept in git) |
| [`site/src/`](../site/src) | The words of each page (`org-*.html`, `com-*.html`), the stylesheet and the form's script |
| [`site/drawings.py`](../site/drawings.py) | The drawings, in the factory app's own style |
| [`site/markup.py`](../site/markup.py) | Turns the guides' Markdown into HTML |
| [`hosting/contact/handler.py`](../hosting/contact/handler.py) | The form's backend: a small AWS Lambda function |
| [`hosting/aws_site.py`](../hosting/aws_site.py) | Makes, publishes and removes the sites and the form's backend on AWS |
| [`.github/workflows/site.yml`](../.github/workflows/site.yml) | Builds, checks and publishes both sites when `main` changes |
| [`tests/test_site.py`](../tests/test_site.py), [`tests/test_contact.py`](../tests/test_contact.py), [`tests/test_hosting_site.py`](../tests/test_hosting_site.py) | Their tests |

## Building and looking at them

```
python3 site/build.py
python3 -m http.server 8800 --bind 127.0.0.1 --directory site/out/org
```

Then open `http://127.0.0.1:8800/`. For the .com, serve `site/out/com` on another port. The builder needs only Python's standard library.

The builder stops, and says why, at a link that leads nowhere: to a guide that is not there, to a heading a guide does not have, to a file that is not in the repository, or between pages of the sites. A link from one guide to another becomes a link to that guide's page; a link to any other file becomes a link to it on GitHub. `docs/EARLY_REVIEW_HISTORY.md` is a record, not a guide, and is left off. The same files in always give the same bytes out.

A new guide in `docs/` becomes a page by itself. It is listed on the guides page under the heading it is given in `GROUPS` in `site/build.py`, or under "More" until it is given one.

## How they are published

Once, by hand, with AWS credentials for the account (`AWS_PROFILE`, and `AWS_REGION` for where the buckets and the form live):

```
python3 hosting/aws_site.py create org --domain openfactoryfloor.org --zone ZONE_ID --www
python3 hosting/aws_site.py create com --domain openfactoryfloor.com --zone ZONE_ID --www
python3 hosting/aws_site.py publisher org --repo theaiengineers/factory
python3 hosting/aws_site.py publisher com --repo theaiengineers/factory
```

`create` makes a private bucket, a certificate proved by a DNS record in the Route 53 zone you name, a CloudFront distribution that alone may read the bucket, and the DNS records for the name and `www.`. It waits for the certificate (usually a few minutes); stopped anywhere, it carries on when run again. Add `--plan` to `create`, `publish`, `contact` or `publisher` to see every command a first run would send, without asking AWS anything.

The pages are served over HTTPS only (plain http is sent to https), TLS 1.2 or later, HTTP/2 and HTTP/3, compressed, with HSTS, `nosniff`, no framing, a referrer policy and a strict Content-Security-Policy that lets a page load only the site's own stylesheet, script and icon. `/guides/setup/` is served from `guides/setup/index.html`, an address without its last slash is sent to the one with it, and `www.` is sent to the bare name.

`publisher` makes the role GitHub Actions takes to publish one site: it may be taken only by a workflow running on this repository's `main` branch, and may only list, put and delete files in that site's bucket and refresh that site's distribution. It needs the account's OpenID Connect provider for GitHub; if there is none it says the one command that adds it, or `--make-provider` adds it.

`publisher` prints the repository variables to set (none is secret): `SITE_REGION`, and for each site `SITE_ORG_ROLE`, `SITE_ORG_BUCKET`, `SITE_ORG_DISTRIBUTION` (and the same with `COM`). From then on every push to `main` that changes `docs/`, `site/` or `README.md` builds both sites, runs their tests, and publishes each site whose variables are set. It can also be run by hand from the Actions tab. It never runs on a pull request.

To publish from your own machine instead: `python3 site/build.py`, then `python3 hosting/aws_site.py publish org --from site/out/org`. Only the files that changed are sent. Files whose names carry a fingerprint (the stylesheet and the script) may be cached for a year; everything else for five minutes.

## The interest form

The form on the .com sends what is typed, as JSON, to a small function (`hosting/contact/handler.py`) at an address of its own. The function checks it strictly and passes it on as plain text to an SNS topic, which emails it to whoever has subscribed. It is made with:

```
python3 hosting/aws_site.py contact com --origin https://openfactoryfloor.com --origin https://www.openfactoryfloor.com
```

That prints the form's address, and the one command with which you subscribe **your own** email address:

```
aws sns subscribe --topic-arn TOPIC_ARN --protocol email --notification-endpoint YOUR_ADDRESS
```

AWS then emails that address a link to confirm, and nothing is sent to it until the link is followed. **The recipient's address lives only in that subscription.** It is not in this repository, the function, its settings or either site, and the tool never asks for it.

Then let the site use the form: set the repository variable `SITE_CONTACT_ENDPOINT` to the printed address (or build by hand with `--contact-endpoint`), and run `create com …` again with `--connect ADDRESS` so the site's Content-Security-Policy lets its pages send to it. Until then the form shows "not open yet" in place of its button, so the site can go up first.

What the function does:

- It takes only POST (and the browser's OPTIONS before it) from the origins you named, only JSON, at most 8 KB.
- Name, email address and message are needed; the project or organisation is not. Each has a length limit, and line breaks and control characters in the one-line fields are refused, so nothing typed can reach an email header. The subject line is always the same.
- A hidden field a person never sees (programs fill it in) and the time the page was open (under three seconds is refused) keep most automated messages out.
- It answers in small JSON of its own words, and never repeats what was sent. Its log says only that a message of so many bytes was passed on, or why one was refused.
- At most two copies run at once, for at most five seconds each, so a flood can neither run up a bill nor fill a mailbox.

Its role may publish to that one topic and write its own log, and nothing else; and the topic refuses a publish from anybody but that role.

## What it costs

In plain words, for two small sites like these:

- **S3 and CloudFront:** pennies a month. A few hundred kilobytes stored, and CloudFront's charges for requests and data, which at this size come to a few pence. The first thousand invalidations a month are free, and a publish makes one.
- **The certificates:** nothing. Certificates from AWS Certificate Manager used with CloudFront are free.
- **DNS:** the Route 53 zone you already have. Lookups of alias records that point at CloudFront are not charged for.
- **The form:** nothing while nobody uses it. A Lambda function and an SNS topic cost nothing standing still, and each message costs a tiny fraction of a penny. Its log is kept a fortnight.
- **GitHub Actions:** a minute or two of a runner for each change to the guides.

Check AWS's prices for your region; none of this is a quote.

## Undoing each thing

| To undo | Do this |
|---|---|
| A publish | Revert the change on `main` (the workflow publishes the reverted pages), or build an older commit and `publish` it by hand. The bucket also keeps older copies of every file for 30 days |
| The workflow publishing | Delete the site's three repository variables: its step is then skipped. Or disable the workflow in the Actions tab |
| The form, but not the site | Clear `SITE_CONTACT_ENDPOINT` (the form says "not open yet" at the next publish), and remove your subscription with `aws sns unsubscribe --subscription-arn …` |
| A whole site | `python3 hosting/aws_site.py delete org` says what it would remove, and removes nothing. `delete org --yes --zone ZONE_ID` removes the DNS records that point at it, the distribution (switched off first, which takes CloudFront a while: run it again if it says so), the CloudFront function, header policy and origin access control, the certificate, the bucket and every file in it, the form's function, topic and role, and the publishing role. It refuses unless every part is its own |
| What `delete` leaves | The form's log group (`aws logs delete-log-group --log-group-name /aws/lambda/factory-site-NAME-contact`), the DNS record that proved the domain for the certificate (a CNAME whose name starts with an underscore), and GitHub's OpenID Connect provider, which other roles in the account may trust |

Everything the tool makes is named `factory-site-NAME…` and tagged `project=factory` and `factory-site=NAME` (or, where AWS allows no tags, says so in its description), so it can always be found and told apart from anything else in the account.
