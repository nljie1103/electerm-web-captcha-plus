# Same pinned build image as build-jar.sh, so the JAR is byte-identical to
# runtime/tianai-service.jar.
FROM maven:3.9.16-eclipse-temurin-21-noble@sha256:99e61abcff91a9b1333463bd8451fb18495d6eba9250ac66a338b518f8278320 AS build
WORKDIR /src
COPY pom.xml .
COPY src ./src
RUN mvn -B -C -DskipTests package

FROM eclipse-temurin:21-jre@sha256:29a28010cbba870b62ada5c495c258393aef8476c9ba886059de4901024bbd6b
WORKDIR /app
COPY --from=build --chown=10001:10001 /src/target/tianai-service-1.0.0.jar /app/service.jar
USER 10001:10001
ENV TIANAI_BIND=0.0.0.0 TIANAI_PORT=8081
EXPOSE 8081
ENTRYPOINT ["java","-Djava.awt.headless=true","-XX:MaxRAMPercentage=65","-jar","/app/service.jar"]
