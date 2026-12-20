FROM python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159
WORKDIR /worker
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY worker.py .
USER 65534:65534
ENTRYPOINT ["python","-m","celery","-A","worker","worker","--pool=solo","--without-gossip","--without-mingle","--loglevel=WARNING"]
