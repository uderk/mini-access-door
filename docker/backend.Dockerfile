# The web backend: the users API and the PIN sync to the door (python/door_web).
FROM python:3.13-slim
WORKDIR /app
COPY python/requirements-web.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements-web.txt
COPY python/door_master door_master
COPY python/door_web door_web
RUN useradd --no-create-home door
USER door
EXPOSE 8000
# Configured by environment variables (see app_from_environment in door_web/app.py).
CMD ["uvicorn", "door_web.app:app_from_environment", "--factory", "--host", "0.0.0.0", "--port", "8000"]
