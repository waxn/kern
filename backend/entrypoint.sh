#!/bin/sh
# Start Kern: make sure the data volume is writable, then run as the unprivileged "kern" user.
set -e

if [ "$(id -u)" = "0" ]; then
	mkdir -p "${KERN_DATA_DIR:-/data}"
	# A new or copied volume can belong to root; hand it to the app user.
	if [ "$(stat -c %u "${KERN_DATA_DIR:-/data}")" != "$(id -u kern)" ]; then
		echo "kern: fixing ownership of ${KERN_DATA_DIR:-/data}"
		chown -R kern:kern "${KERN_DATA_DIR:-/data}"
	fi
	groups="--init-groups"
	# The home page's search engine (docker-compose.yml, service "searxng") reads its settings from a
	# volume shared with this service: write them, with a secret made once and kept there.
	if [ -d /searxng ] && [ -z "${1:-}" ]; then
		[ -s /searxng/.secret ] || (umask 077; head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > /searxng/.secret)
		secret="${KERN_SEARXNG_SECRET:-$(cat /searxng/.secret)}"
		sed "s/@@SECRET@@/$(printf '%s' "$secret" | tr -cd 'A-Za-z0-9_-')/" /app/home/searxng-settings.yml > /searxng/settings.yml.new
		chmod 644 /searxng/settings.yml.new && mv /searxng/settings.yml.new /searxng/settings.yml
	fi
	if [ "${1:-}" = "apps-worker" ]; then
		# Kern reads an app's folder through the "kern" group. Folders made by an image where that group
		# had another id are handed back to it (no app is running yet; links are never followed).
		for home in "${KERN_DATA_DIR:-/data}"/apps/*/home; do
			if [ -d "$home" ] && [ ! -L "$home" ] && [ "$(stat -c %g "$home")" != "$(id -g kern)" ]; then
				echo "kern: fixing the group of $home"
				# -depth: home itself comes last, so an interrupted run is picked up again.
				find "$home" -depth ! -group kern -execdir chgrp -h kern {} + \
					|| echo "kern: could not fix every file in $home" >&2
			fi
		done
		# The apps service starts every app as a user of its own (kernapps/isolation.py), so it keeps
		# exactly the capabilities that needs: switching users, handing an app its folder, stopping it.
		caps="+setuid,+setgid,+chown,+kill"
		exec setpriv --reuid=kern --regid=kern --init-groups --inh-caps="$caps" --ambient-caps="$caps" \
			--bounding-set="-all,$caps" "$0" "$@"
	fi
	if [ "${1:-}" = "ci-worker" ] || [ "${1:-}" = "ci-guard" ]; then
		# The guard's socket lives in a volume shared by the guard and the CI worker (docker-compose.yml).
		gdir="$(dirname "${KERN_DOCKER_GUARD_SOCKET:-/run/kern-docker/docker.sock}")"
		if [ -d "$gdir" ]; then chown kern:kern "$gdir" && chmod 750 "$gdir"; fi
	fi
	sock="${KERN_DOCKER_UPSTREAM:-/var/run/docker.sock}"
	if [ "${1:-}" = "ci-guard" ] && [ -S "$sock" ]; then
		# Only the guard holds the Docker socket, which belongs to the host's docker group.
		groups="--groups=$(stat -c %g "$sock"),$(id -g kern)"
	fi
	exec setpriv --reuid=kern --regid=kern "$groups" "$0" "$@"
fi

# Files Kern writes are not readable by other users (apps run as users of their own).
umask 027

if ! touch "${KERN_DATA_DIR:-/data}/.write-test" 2>/dev/null; then
	echo "kern: cannot write to ${KERN_DATA_DIR:-/data} (running as uid $(id -u)). Check the volume's permissions." >&2
	exit 1
fi
rm -f "${KERN_DATA_DIR:-/data}/.write-test"

if [ "${1:-}" = "mail-worker" ]; then
	# The mail service (docker-compose.yml): the backend has already migrated everything.
	export KERN_MAIL_DNS_RESTART_SECONDS="${KERN_MAIL_DNS_RESTART_SECONDS-600}"
	exec python manage.py mail_worker
fi
if [ "${1:-}" = "ci-worker" ]; then
	# The ci service (docker-compose.yml): runs queued CI pipelines of the git server.
	exec python manage.py ci_worker
fi
if [ "${1:-}" = "ci-guard" ]; then
	# The docker-guard service: the only holder of the host's Docker socket (notes/dockerguard.py).
	exec python -m notes.dockerguard
fi
if [ "${1:-}" = "apps-worker" ]; then
	# The apps service (docker-compose.yml): runs your apps and serves them at /<path>/.
	export KERN_APPS_BIND="${KERN_APPS_BIND:-0.0.0.0}"
	exec python manage.py apps_worker
fi
if [ "${1:-}" = "ssh-server" ]; then
	# The ssh service (docker-compose.yml): git over SSH with public keys.
	exec python manage.py ssh_server --port 2222
fi
if [ "$#" -gt 0 ]; then
	# One-off commands: docker compose run --rm backend python manage.py …
	exec "$@"
fi

python manage.py kern_boot
# --limit-request-line: a mail picture's address travels inside Kern's own (mail/imgproxy.py) and is often
# longer than the default 4094; this is gunicorn's maximum, and about what nginx passes on.
exec gunicorn kern.wsgi:application --bind 0.0.0.0:8000 --workers 2 --threads 12 --timeout 600 \
	--limit-request-line 8190 \
	--no-control-socket --access-logfile - --error-logfile -
