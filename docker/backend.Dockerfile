FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /workspace
COPY --from=backend_source /pom.xml ./
COPY --from=backend_source /src ./src
RUN test -f src/main/java/gov/nih/nci/bento/model/ConfigurationDAO.java \
    || { echo "Backend source is missing bento-backend-core; initialize submodules for a local checkout" >&2; exit 1; }
RUN --mount=type=cache,target=/root/.m2 mvn -B package -DskipTests

FROM tomcat:11.0.23-jdk17-temurin-noble
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* /usr/local/tomcat/webapps/ROOT \
        /usr/local/tomcat/webapps.dist
COPY --from=build /workspace/target/ICDC-*.war /usr/local/tomcat/webapps/ROOT.war
