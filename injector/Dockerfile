FROM alpine:3.22
RUN apk add --no-cache iptables iproute2 python3
COPY agent.py /usr/local/bin/agent.py
ENTRYPOINT ["python3", "-I", "/usr/local/bin/agent.py"]
