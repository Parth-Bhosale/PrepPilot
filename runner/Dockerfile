# Worker image: Python 3.12, Java 21 and g++ in one image (see contracts/api.md, "Running code").
#   docker build -t preppilot-runner runner
#   docker build --target test -t preppilot-runner-test runner && docker run --rm --network none preppilot-runner-test
FROM public.ecr.aws/docker/library/eclipse-temurin:21-jdk AS jdk

FROM public.ecr.aws/docker/library/python:3.12-slim-bookworm AS base
COPY --from=jdk /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk \
    PATH=/opt/java/openjdk/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    PYTHONDONTWRITEBYTECODE=1 \
    RUNNER_SANDBOX_USER=sandbox
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ tini \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 2000 sandbox \
 && useradd --uid 2000 --gid 2000 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin sandbox
WORKDIR /app
COPY requirements.txt /app/runner/requirements.txt
RUN pip install --no-cache-dir -r /app/runner/requirements.txt
COPY . /app/runner
# The worker stays root only to switch each run to the sandbox user; candidate code never runs as root.
# tini reaps processes that candidate code leaves behind.
ENTRYPOINT ["tini", "--"]

FROM base AS test
RUN pip install --no-cache-dir pytest "moto[dynamodb,sqs]>=5,<6"
CMD ["python3", "-m", "pytest", "-q", "runner/tests"]

FROM base AS runtime
CMD ["python3", "-m", "runner.worker"]
