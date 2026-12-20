FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates tzdata && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 --no-create-home board && mkdir /data && chown board /data && chmod 700 /data
COPY manage.py serve.py VERSION ./
COPY desk desk
COPY templates templates
COPY static static
ENV BOARD_REPOSITORY=kochjoey/couch-pups-boarding BOARD_BIND=0.0.0.0:8787 BOARD_PLATFORM=docker BOARD_DATA=/data PYTHONDONTWRITEBYTECODE=1
USER board
VOLUME /data
EXPOSE 8787
CMD ["sh","-ec","umask 077; if [ ! -e /data/release-state ] && [ ! -e /data/release-recovery ]; then python manage.py migrate --noinput; python manage.py initialize; fi; exec python serve.py"]
