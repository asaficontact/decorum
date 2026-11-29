FROM node:24.21.0-bookworm-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
    python3 git curl xz-utils ca-certificates ripgrep fd-find \
    && ln -s /usr/bin/fdfind /usr/local/bin/fd \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /app && cd /app && git init -q \
    && git config user.name witness && git config user.email witness@example.test \
    && echo baseline > README.md && git add README.md && git commit -qm baseline
WORKDIR /app
CMD ["sleep", "infinity"]
