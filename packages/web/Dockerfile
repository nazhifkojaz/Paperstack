FROM node:22-bookworm-slim AS build

WORKDIR /app

ENV CI=true

RUN corepack enable && corepack prepare pnpm@10.31.0 --activate

COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY packages/api-client/package.json packages/api-client/package.json
COPY packages/web/package.json packages/web/package.json
RUN pnpm install --frozen-lockfile --filter web...

COPY packages/api-client packages/api-client
COPY packages/web packages/web
RUN pnpm --filter web build

FROM nginx:1.30-alpine-slim

COPY packages/web/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/packages/web/dist /usr/share/nginx/html

USER nginx
RUN nginx -t && rm -f /tmp/nginx.pid

EXPOSE 8080
