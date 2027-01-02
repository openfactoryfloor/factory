# The Open Factory Floor app, hosted for a team: one container, one project. See docs/HOSTING.md.
# Build from the top of the repository:   docker build -f hosting/Dockerfile -t factory-app .
#
# The base image is named by its digest, so the same build gives the same thing. Move it in a reviewed pull request.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

# The one dependency, by version and by the hash of its file (requirements.txt).
COPY requirements.txt .
RUN python3 -m pip install --no-cache-dir --require-hashes --only-binary :all: -r requirements.txt

COPY factory ./factory

# Open Factory Floor's main line up to this commit, for the floor's Request page (factory/intake.py, MAIN_LINE): which
# builder versions it knows. hosting/aws_floor.py gives it. By hand: --build-arg MAIN_LINE="$(git rev-list --first-parent HEAD)"
ARG MAIN_LINE=""
RUN printf '%s\n' $MAIN_LINE > factory/main_line.txt

# The release this is (factory/__init__.py): the tag's number. hosting/aws_floor.py gives it. By hand: --build-arg VERSION=1.2.3
ARG VERSION=""
RUN printf '%s\n' "$VERSION" > factory/version.txt

# It needs no file of its own and writes none: it runs as nobody in particular.
USER 65534:65534
EXPOSE 8080

# What it is told when it is run (none of it secret, but the one marked so):
#   FACTORY_HOSTED     the https address people will use, e.g. https://floor.example.com
#   FACTORY_SIGN_IN    the public client id of the GitHub App people sign in with
#   GITHUB_REPOSITORY  OWNER/REPO, the project
#   GITHUB_REPOSITORIES  in its place, several projects on one server: OWNER/REPO,OWNER/REPO (optional)
#   FACTORY_SIGN_IN_SECRET  SECRET. The GitHub App's client secret: people then sign in with one click (optional).
#                      Give it when the container is run, from where the platform keeps secrets. Never write it in this file.
#   FACTORY_DECIDE     1 to allow deciding from the page (optional)
#   FACTORY_LET_IN     write (the default) or read (optional)
#   FACTORY_THEME      the floor's own theme, such as control-room (optional; classic when not given). docs/THEMES.md
#   FACTORY_SETUP_GUIDE  the https address of the setup guide shown for a project with no factory.yml yet (optional;
#                      https://openfactoryfloor.org/guides/setup/ when not given). docs/HOSTING.md
#   FACTORY_KEEP       where to keep the history across restarts: a mounted directory, or s3://BUCKET/PREFIX (optional)
#   FACTORY_SESSIONS_KEY  an AWS KMS key (id, alias or ARN): people then stay signed in across a restart (optional, with
#                      FACTORY_KEEP). Without it no token of any kind is kept anywhere but in memory. With it, each
#                      signed-in person's refresh token is kept beside the history, locked by that key, and nothing else
#                      that could become access: no access token, and not the client secret. docs/HOSTING.md says more.
ENTRYPOINT ["python3", "-m", "factory.app", "--port", "8080"]
