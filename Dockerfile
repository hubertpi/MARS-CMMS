FROM nginx:alpine
COPY web/index.html web/styles.css web/app.js /usr/share/nginx/html/
EXPOSE 80
