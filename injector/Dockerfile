FROM alpine:3.22
RUN apk add --no-cache iptables
# Exits promptly on SIGTERM; all work happens through `docker exec`.
CMD ["sh", "-c", "trap 'exit 0' TERM; sleep infinity & wait"]
