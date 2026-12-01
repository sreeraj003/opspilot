# TLS certificates (optional)

Only needed when `OPSPILOT_TLS` points at your own certificate, for example

    OPSPILOT_TLS=/certs/fullchain.pem /certs/privkey.pem

Put the PEM files here. This folder is mounted read-only into the proxy
container at `/certs`. `*.pem`, `*.key` and `*.crt` files are git-ignored.
Keep the private key readable only by root: `chmod 600 deploy/certs/*.pem`
(the proxy runs as root inside its container, with all other capabilities dropped).
