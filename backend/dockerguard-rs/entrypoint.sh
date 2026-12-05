#!/bin/sh
# Start the Docker guard as the unprivileged "kern" user, with access to the host's Docker socket.
set -e
listen="${KERN_DOCKER_GUARD_SOCKET:-/run/kern-docker/docker.sock}"
if [ "$(id -u)" = "0" ]; then
	# The guard's socket lives in a volume shared by the guard and the CI worker (docker-compose.yml).
	dir="$(dirname "$listen")"
	mkdir -p "$dir"
	chown kern:kern "$dir" && chmod 750 "$dir"
	sock="${KERN_DOCKER_UPSTREAM:-/var/run/docker.sock}"
	groups="--init-groups"
	if [ -S "$sock" ]; then
		# Only the guard holds the Docker socket, which belongs to the host's docker group.
		groups="--groups=$(stat -c %g "$sock"),$(id -g kern)"
	fi
	exec setpriv --reuid=kern --regid=kern "$groups" "$0" "$@"
fi
umask 117 # the socket: rw for the kern user and group only
exec /usr/local/bin/kern-docker-guard "$@"
