FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY . .
# keep the build inside a small server's memory (4 GB hosts thrashed swap when it ran next to the database)
ENV NODE_OPTIONS=--max-old-space-size=1024
# The git commit shown on the About page (docker compose passes it from NETSYNC_COMMIT).
ARG NETSYNC_COMMIT=
ENV NETSYNC_COMMIT=$NETSYNC_COMMIT
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
