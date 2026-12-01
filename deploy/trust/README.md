# Extra trusted CA certificates for the company API connector (optional)

If your company API's HTTPS certificate is issued by an internal certificate
authority, copy that CA certificate (PEM) here, for example
`deploy/trust/company-ca.pem`, and set in `.env`:

    CONNECTOR_CA_BUNDLE=/etc/opspilot/trust/company-ca.pem

then `./deploy/opspilot restart backend`. This folder is mounted read-only into
the backend container at `/etc/opspilot/trust`. Certificates are public; never
put private keys here. TLS verification is never disabled.
