FROM node:22-alpine AS build
WORKDIR /app
ENV HUSKY=0 NODE_OPTIONS=--max-old-space-size=4096
RUN apk add --no-cache git
COPY --from=frontend_source /package.json /package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --legacy-peer-deps --no-audit --no-fund
COPY --from=frontend_source /config ./config
COPY --from=frontend_source /webpack ./webpack
COPY --from=frontend_source /src ./src
COPY --from=frontend_source /public ./public
COPY --from=frontend_source /tsconfig.json /postcss.config.js ./
ARG FRONTEND_DEBUG_BUILD=false
RUN case "$FRONTEND_DEBUG_BUILD" in \
      true) npm run build:debug ;; \
      false) npm run build ;; \
      *) echo "FRONTEND_DEBUG_BUILD must be true or false" >&2; exit 1 ;; \
    esac

FROM nginx:stable-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY --from=frontend_source /configure/inject.template.js /usr/share/nginx/html/inject.template.js
COPY --from=frontend_source /configure/entrypoint.sh /entrypoint.sh
COPY frontend.nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
ENTRYPOINT ["sh", "-eu", "/entrypoint.sh"]
