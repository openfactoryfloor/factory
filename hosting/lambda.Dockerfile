# The Open Factory Floor app on AWS Lambda: one function, one or several projects. See docs/SERVERLESS.md.
# Built and pushed by hosting/aws_serverless.py (`image VERSION`), from the top of the repository:
#   docker buildx build --platform linux/arm64 -f hosting/lambda.Dockerfile -t factory-app:VERSION-lambda .
#
# The base is AWS's own image for Python on Lambda: it holds the piece that takes each event from Lambda and
# hands it to the handler named at the bottom. It is named by its digest, so the same build gives the same
# thing. Move it in a reviewed pull request, and move it now and then: unlike a function sent to Lambda as a
# zip file, an image is not patched by AWS.
#
# The base image is named by its digest (that of the whole list, which covers arm64), as read on 3 December 2026
# with   docker buildx imagetools inspect public.ecr.aws/lambda/python:3.13 . Move it in a reviewed pull request.
# `image` refuses to build from a row of noughts, which is what stood here before the real one was looked up.
FROM public.ecr.aws/lambda/python:3.13@sha256:35ed88703c369b1c3cb08485bbb10dd3afee93b950023f0a22f997d1897a30db

ENV PYTHONDONTWRITEBYTECODE=1

# The one dependency, by version and by the hash of its file (requirements.txt), beside the app.
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/requirements.txt --target "${LAMBDA_TASK_ROOT}"

COPY factory ${LAMBDA_TASK_ROOT}/factory

# Open Factory Floor's main line up to this commit, for the floor's Request page (factory/intake.py, MAIN_LINE): which
# builder versions it knows. hosting/aws_floor.py gives it. By hand: --build-arg MAIN_LINE="$(git rev-list --first-parent HEAD)"
ARG MAIN_LINE=""
RUN printf '%s\n' $MAIN_LINE > "${LAMBDA_TASK_ROOT}/factory/main_line.txt"

# The release this is (factory/__init__.py): the tag's number. hosting/aws_floor.py gives it. By hand: --build-arg VERSION=1.2.3
ARG VERSION=""
RUN printf '%s\n' "$VERSION" > "${LAMBDA_TASK_ROOT}/factory/version.txt"

# What it is told when it is run: the function's environment variables, set by hosting/aws_serverless.py. They are
# hosting/Dockerfile's, and none of them is secret:
#   FACTORY_HOSTED     the function's own address, https://ID.lambda-url.REGION.on.aws. Without it every request is answered 503
#   FACTORY_STORE      dynamodb://TABLE. On Lambda a copy remembers nothing itself, so this is needed
#   FACTORY_KEEP       s3://BUCKET/PREFIX, and FACTORY_SESSIONS_KEY, a KMS key: both needed by the store
#   FACTORY_SIGN_IN, GITHUB_REPOSITORY or GITHUB_REPOSITORIES, FACTORY_DECIDE, FACTORY_LET_IN, FACTORY_THEME, FACTORY_SETUP_GUIDE   as hosting/Dockerfile says
#   FACTORY_SIGN_IN_SECRET_FROM   the NAME of the Secrets Manager secret that holds the GitHub App's client secret
#                      (optional: people then sign in with one click). The function reads it itself as it starts.
#                      Never put the secret itself in a function's settings: anybody who may look at the function can read them.
CMD ["factory.on_lambda.handler"]
