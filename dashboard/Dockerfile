FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py index.html ./
RUN useradd --system dashboard && mkdir /data && chown dashboard /data
USER dashboard
ENV DASHBOARD_DB=/data/dashboard.db
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "app:from_env", "--factory", "--host", "0.0.0.0", "--port", "8000"]
