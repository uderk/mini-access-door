# The PC door simulator (Stage A) as a container: the default door of `docker compose up`.
# Built with plain g++: PlatformIO's "sim" environment adds nothing else on Linux (see
# firmware/scripts/platform_libs.py, which only adds Windows libraries). The compiler's default C++
# standard, as PlatformIO uses; door_core itself must stay C++11 (checked in CI stage 1).
FROM debian:bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY firmware/lib/door_core lib/door_core
COPY firmware/src/sim src/sim
RUN g++ -O2 -Wall -Wextra -Ilib/door_core lib/door_core/*.cpp src/sim/*.cpp -o door-simulator

FROM debian:bookworm-slim
COPY --from=build /src/door-simulator /usr/local/bin/door-simulator
RUN useradd --no-create-home door
USER door
EXPOSE 5020
# 0.0.0.0 inside the container, so the backend container can reach it; compose.yaml publishes the
# port on 127.0.0.1 only.
CMD ["door-simulator", "--host", "0.0.0.0", "--port", "5020"]
