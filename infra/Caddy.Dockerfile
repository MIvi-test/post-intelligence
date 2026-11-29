FROM caddy:2-alpine

RUN addgroup -S -g 10002 caddy \
    && adduser -S -D -H -u 10002 -G caddy caddy \
    && setcap -r /usr/bin/caddy \
    && chown -R caddy:caddy /data /config \
    && chmod 0700 /data /data/caddy /config /config/caddy

USER 10002:10002
