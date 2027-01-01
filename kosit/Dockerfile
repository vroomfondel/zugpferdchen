FROM docker.io/library/python:3-alpine AS fetch
ARG VALIDATOR_VERSION=1.6.3
ARG VALIDATOR_SHA256=799e64befca97d4080e03608c80b85dd5a5ecc5f4ae4f35d1116ec2855b9a7c9
ARG XR30_RELEASE=v2026-08-31
ARG XR30_FILE=xrechnung-3.0.2-validator-configuration-2026-08-31.zip
ARG XR30_SHA256=2530cd107c414511c5d0462ec10f886910395abfca820db82e83d70bf01221a8
ARG XR23_RELEASE=release-2023-05-12
ARG XR23_FILE=validator-configuration-xrechnung_2.3.1_2023-05-12.zip
ARG XR23_SHA256=631c975abe8a7aa8258c5192fa68bc2d629cdfca1109379fac1349c079baae7a
ARG XR22_RELEASE=release-2022-11-15
ARG XR22_FILE=validator-configuration-xrechnung_2.2.0_2022-11-15.zip
ARG XR22_SHA256=cd77d613f58d48df2bbcccbe53b636ac447d65f3914c1cbc3fa3a1edb1955a5b
ARG XR21_RELEASE=release-2021-11-15
ARG XR21_FILE=validator-configuration-xrechnung_2.1.1_2021-11-15.zip
ARG XR21_SHA256=837e77099cfd0a0b199fe2ebe78269ca29d01d99c038efed946d8a02806ce799
ARG XR20_RELEASE=release-2020-12-31
ARG XR20_FILE=validator-configuration-xrechnung_2.0.1_2020-12-31.zip
ARG XR20_SHA256=2a8db484476854c7106196b1c214a3a5a30eea54438b3955d4647a9abeaf4415
WORKDIR /opt/v
COPY prune.py /tmp/prune.py
RUN set -eu; \
    fetch() { \
      wget -q -O /tmp/cfg.zip "https://github.com/itplr-kosit/validator-configuration-xrechnung/releases/download/$2/$3"; \
      printf '%s  %s\n' "$4" /tmp/cfg.zip | sha256sum -c -; \
      mkdir -p "cfg/$1"; unzip -q /tmp/cfg.zip -d "cfg/$1"; rm /tmp/cfg.zip; \
    }; \
    wget -q -O validator.jar "https://github.com/itplr-kosit/validator/releases/download/v${VALIDATOR_VERSION}/validator-${VALIDATOR_VERSION}-standalone.jar"; \
    printf '%s  %s\n' "${VALIDATOR_SHA256}" validator.jar | sha256sum -c -; \
    fetch 30 "${XR30_RELEASE}" "${XR30_FILE}" "${XR30_SHA256}"; \
    fetch 23 "${XR23_RELEASE}" "${XR23_FILE}" "${XR23_SHA256}"; \
    fetch 22 "${XR22_RELEASE}" "${XR22_FILE}" "${XR22_SHA256}"; \
    fetch 21 "${XR21_RELEASE}" "${XR21_FILE}" "${XR21_SHA256}"; \
    fetch 20 "${XR20_RELEASE}" "${XR20_FILE}" "${XR20_SHA256}"; \
    python /tmp/prune.py cfg/23/scenarios.xml cfg/22/scenarios.xml cfg/21/scenarios.xml cfg/20/scenarios.xml; \
    grep -q 'urn:xeinkauf.de:kosit:xrechnung_3.0' cfg/30/scenarios.xml; \
    for v in 23 22 21 20; do grep -q "urn:xoev-de:kosit:standard:xrechnung_2.${v#2}" "cfg/$v/scenarios.xml"; done

FROM docker.io/library/eclipse-temurin:21-jre-alpine
RUN apk add --no-cache tini
COPY --from=fetch /opt/v /opt/v
WORKDIR /opt/v
USER 1000:1000
EXPOSE 8080

ARG BUILDTIME=unknown
LABEL org.opencontainers.image.title="KoSIT XRechnung Validator" \
      org.opencontainers.image.source="https://github.com/vroomfondel/zugpferdchen" \
      org.opencontainers.image.created="${BUILDTIME}"

# -r has to be absolute, "." normalizes to cfg/./ and every resource is rejected
ENTRYPOINT ["/sbin/tini", "--", "java", "-jar", "validator.jar", \
  "-s", "xr30=cfg/30/scenarios.xml", "-r", "xr30=/opt/v/cfg/30", \
  "-s", "xr23=cfg/23/scenarios.xml", "-r", "xr23=/opt/v/cfg/23", \
  "-s", "xr22=cfg/22/scenarios.xml", "-r", "xr22=/opt/v/cfg/22", \
  "-s", "xr21=cfg/21/scenarios.xml", "-r", "xr21=/opt/v/cfg/21", \
  "-s", "xr20=cfg/20/scenarios.xml", "-r", "xr20=/opt/v/cfg/20", \
  "-D", "-H", "0.0.0.0", "-P", "8080"]
