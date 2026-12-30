FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY . .
# keep the build inside a small server's memory (4 GB hosts thrashed swap when it ran next to the database)
ENV NODE_OPTIONS=--max-old-space-size=1024
# Version and git commit shown on the About page (scripts/update.sh sets them; see scripts/version.sh).
ARG NETSYNC_VERSION=
ARG NETSYNC_COMMIT=
ENV NETSYNC_VERSION=$NETSYNC_VERSION NETSYNC_COMMIT=$NETSYNC_COMMIT
RUN npm run build
# Compressed once here, so nginx sends the .gz files as they are (gzip_static in nginx.conf)
RUN find dist -type f \( -name "*.js" -o -name "*.css" -o -name "*.svg" -o -name "*.html" -o -name "*.json" -o -name "*.webmanifest" \) -size +1k -exec gzip -9 -k {} +

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
