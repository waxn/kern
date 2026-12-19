FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:stable-alpine
# Kern's own config (nginx/kern.conf.template) replaces the image's default site.
RUN rm -f /etc/nginx/conf.d/default.conf
COPY nginx/headers.conf nginx/proxy.conf nginx/kern-locations.conf /etc/nginx/kern/
COPY nginx/kern.conf.template /etc/nginx/templates/kern.conf.template
COPY --chmod=0755 nginx/25-kern-real-ip.sh /docker-entrypoint.d/25-kern-real-ip.sh
COPY --from=build /app/build /srv
# Only Kern's own variables are filled into the template (nginx's $host and friends stay as they are).
ENV KERN_HTTPS=0 KERN_TRUSTED_PROXIES="" NGINX_ENVSUBST_FILTER="^KERN_"
# A broken config fails the build here, not the deploy. Upstreams are looked up at run time.
RUN /docker-entrypoint.d/25-kern-real-ip.sh \
	&& envsubst '${KERN_HTTPS}' < /etc/nginx/templates/kern.conf.template > /etc/nginx/conf.d/kern.conf \
	&& nginx -t \
	&& rm /etc/nginx/conf.d/kern.conf /etc/nginx/conf.d/00-kern-real-ip.conf
EXPOSE 80 81 82 83
