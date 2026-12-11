# Node and npm are copied from the official image below: user apps (kernapps/) run npm and node.
FROM node:24-slim AS node

# 3.14: the mail worker uses imaplib IDLE (added in 3.14).
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 KERN_DATA_DIR=/data
WORKDIR /app

# ffmpeg merges yt-dlp downloads; git powers the built-in git server (git http-backend);
# libstdc++6 is what the copied Node binary links against.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg git libstdc++6 \
	&& rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
# npm and npx, for apps (kernapps/) whose package.json has dependencies.
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
	&& ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# The group id is fixed: app folders on the data volume are shared with Kern through this group, and an
# unpinned id changes when the packages above change.
RUN groupadd --system --gid 10001 kern \
	&& useradd --system --uid 10001 --gid kern --home-dir /data --no-create-home kern \
	&& mkdir -p /data && chown kern:kern /data && chmod +x /app/entrypoint.sh
VOLUME /data
EXPOSE 8000

# Starts as root only long enough to fix the data volume's ownership, then drops to "kern".
ENTRYPOINT ["/app/entrypoint.sh"]
