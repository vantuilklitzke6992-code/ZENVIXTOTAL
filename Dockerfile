FROM python:3.14-slim

WORKDIR /app
ENV APP_ENV=production

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN addgroup --system zenvix && adduser --system --ingroup zenvix zenvix \
    && mkdir -p /app/instance/uploads_privados /app/static/uploads \
    && chown -R zenvix:zenvix /app/instance /app/static/uploads

USER zenvix

EXPOSE 5000

CMD ["python", "app.py"]
