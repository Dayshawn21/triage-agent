FROM python:3.12-slim
ENV TZ=America/Chicago
# Work inside this folder
WORKDIR /app
# Install the packages
COPY requirements.txt .
RUN pip install -r requirements.txt
# Copy in the rest of your code
COPY . .
# Run as a normal user, not root. It only needs to write to these two folders.
RUN useradd --uid 10001 agent && mkdir -p data logs && chown agent data logs
USER 10001
# What runs when the container starts
CMD ["python", "triage.py"]