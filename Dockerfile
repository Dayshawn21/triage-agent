FROM python:3.12-slim
FROM python:3.12-slim
ENV TZ=America/Chicago
# Work inside this folder
WORKDIR /app
# Install the packages
COPY requirements.txt .
RUN pip install -r requirements.txt
# Copy in the rest of your code
COPY . .
# What runs when the container starts
CMD ["python", "triage.py"]