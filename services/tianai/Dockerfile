FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
COPY src ./src
RUN mvn -B -DskipTests package

FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=build --chown=10001:10001 /src/target/tianai-service-1.0.0.jar /app/service.jar
USER 10001:10001
ENV TIANAI_BIND=0.0.0.0 TIANAI_PORT=8081
EXPOSE 8081
ENTRYPOINT ["java","-Djava.awt.headless=true","-XX:MaxRAMPercentage=65","-jar","/app/service.jar"]
