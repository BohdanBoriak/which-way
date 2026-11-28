# Build the Vite application.
FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

# Serve the static build, proxy /api/ to the backend, and expose published artifacts under /data/.
FROM nginx:1.28-alpine
COPY --chmod=0644 nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
RUN chmod -R u=rwX,go=rX /usr/share/nginx/html
EXPOSE 80
