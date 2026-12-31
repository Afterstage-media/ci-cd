FROM node:24-alpine AS build
WORKDIR /app
ARG VITE_R2_MEDIA_UPLOADS=false
ENV VITE_R2_MEDIA_UPLOADS=$VITE_R2_MEDIA_UPLOADS
ARG VITE_R2_MULTIPART_UPLOADS=false
ENV VITE_R2_MULTIPART_UPLOADS=$VITE_R2_MULTIPART_UPLOADS
COPY frontend/package*.json ./
RUN npm ci --ignore-scripts
COPY frontend ./
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY ci-cd/infra/nginx.conf /etc/nginx/conf.d/default.conf
