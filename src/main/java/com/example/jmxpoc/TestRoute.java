package com.example.jmxpoc;

import org.apache.camel.builder.RouteBuilder;
import org.springframework.stereotype.Component;

@Component
public class TestRoute extends RouteBuilder {

    @Override
    public void configure() {
        from("undertow:http://0.0.0.0:{{app.http.port}}/test")
            .routeId("undertow-test-route")
            .process(exchange -> Thread.sleep(10))
            .setBody().constant("OK");
    }
}
