FROM openbao/openbao:2.7.4

# Only package installation needs root. Run the CLI as the upstream user.
USER root
RUN apk add --no-cache jq openssl curl
USER openbao
