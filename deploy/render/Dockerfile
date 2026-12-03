# The always-on copy of the web app, for Render (render.yaml; docs/paylasim.md).
# Build context: the repository root. Code and libraries are baked in: there is no disk and no
# bind mount on the host; publishing a new version is building this image again, which Render
# does on every push to main.
FROM php:8.3-apache

RUN apt-get update \
 && apt-get install -y --no-install-recommends unzip git libonig-dev ca-certificates \
 && docker-php-ext-install pdo_mysql mbstring opcache \
 && a2enmod rewrite headers \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

COPY --from=composer:2 /usr/bin/composer /usr/bin/composer

ENV APACHE_DOCUMENT_ROOT=/var/www/html/public
RUN sed -ri 's!/var/www/html!${APACHE_DOCUMENT_ROOT}!g' /etc/apache2/sites-available/*.conf \
 && sed -ri 's!AllowOverride None!AllowOverride All!g' /etc/apache2/apache2.conf

WORKDIR /var/www/html
COPY backend/composer.json ./
RUN composer install --no-dev --no-interaction --no-progress --prefer-dist --no-scripts

COPY backend/public ./public
COPY backend/src ./src
COPY pipeline/finsent/resources /var/www/resources
RUN composer dump-autoload --optimize --no-dev

COPY deploy/render/php.ini /usr/local/etc/php/conf.d/finsent.ini
COPY deploy/render/apache.conf /etc/apache2/conf-enabled/finsent.conf
COPY deploy/render/start.sh /usr/local/bin/finsent-start
RUN chmod +x /usr/local/bin/finsent-start

# A copy on the internet is a shared copy: it answers nothing to somebody who was not let in.
# The database is reached over TLS, checked against the system's certificate authorities.
# Its data changes only when the owner's machine pushes: answers that are the same for every
# visitor are kept in the database between pushes (backend/src/Cache.php).
ENV FINSENT_RESOURCES=/var/www/resources \
    FINSENT_REQUIRE_LOGIN=1 \
    FINSENT_CACHE=1 \
    MYSQL_SSL_CA=/etc/ssl/certs/ca-certificates.crt

CMD ["finsent-start"]
