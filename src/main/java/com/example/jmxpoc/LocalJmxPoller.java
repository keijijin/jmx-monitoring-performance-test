package com.example.jmxpoc;

import java.io.BufferedWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

import javax.management.AttributeList;
import javax.management.MBeanServerConnection;
import javax.management.ObjectName;
import javax.management.remote.JMXConnector;
import javax.management.remote.JMXConnectorFactory;
import javax.management.remote.JMXServiceURL;

public final class LocalJmxPoller {

    private static final ObjectName EQE_BEAN = objectName("jboss.threads:type=thread-pool,name=\"XNIO-1\"");
    private static final String[] XNIO_ATTRIBUTES = {
        "WorkerPoolSize",
        "CoreWorkerPoolSize",
        "MaxWorkerPoolSize",
        "WorkerQueueSize",
        "BusyWorkerThreadCount",
        "IoThreadCount"
    };
    private static final String[] EQE_ATTRIBUTES = {
        "ActiveCount",
        "QueueSize",
        "MaxThreads"
    };

    private LocalJmxPoller() {
    }

    public static void main(String[] args) throws Exception {
        Map<String, String> options = parseArgs(args);
        String serviceUrl = required(options, "--service-url");
        String username = required(options, "--username");
        String password = required(options, "--password");
        String workerName = options.getOrDefault("--worker-name", "XNIO-1");
        Path output = Path.of(required(options, "--output"));
        int intervalMillis = Integer.parseInt(options.getOrDefault("--interval-millis", "30000"));
        int durationSeconds = Integer.parseInt(options.getOrDefault("--duration-seconds", "300"));
        boolean queryNames = Boolean.parseBoolean(options.getOrDefault("--query-names", "false"));

        Files.createDirectories(output.getParent());
        try (BufferedWriter writer = Files.newBufferedWriter(output, StandardCharsets.UTF_8)) {
            writer.write("timestamp,elapsed_ms,query_count,xnio_worker_pool_size,xnio_busy_worker_thread_count,xnio_io_thread_count,eqe_active_count,eqe_queue_size,eqe_max_threads\n");
            writer.flush();

            Map<String, Object> environment = new HashMap<>();
            environment.put(JMXConnector.CREDENTIALS, new String[] { username, password });

            Instant start = Instant.now();
            JMXServiceURL url = new JMXServiceURL(serviceUrl);
            try (JMXConnector connector = JMXConnectorFactory.connect(url, environment)) {
                MBeanServerConnection connection = connector.getMBeanServerConnection();
                ObjectName xnioBean = resolveXnioBean(connection, workerName);
                while (Duration.between(start, Instant.now()).getSeconds() < durationSeconds) {
                    long elapsedMillis = Duration.between(start, Instant.now()).toMillis();
                    int queryCount = queryNames ? connection.queryNames(null, null).size() : 0;

                    Map<String, Object> xnioValues = readAttributes(connection, xnioBean, XNIO_ATTRIBUTES);
                    Map<String, Object> eqeValues = readAttributes(connection, EQE_BEAN, EQE_ATTRIBUTES);

                    writer.write(String.join(",",
                        Instant.now().toString(),
                        String.valueOf(elapsedMillis),
                        String.valueOf(queryCount),
                        valueOf(xnioValues, "WorkerPoolSize"),
                        valueOf(xnioValues, "BusyWorkerThreadCount"),
                        valueOf(xnioValues, "IoThreadCount"),
                        valueOf(eqeValues, "ActiveCount"),
                        valueOf(eqeValues, "QueueSize"),
                        valueOf(eqeValues, "MaxThreads")));
                    writer.newLine();
                    writer.flush();

                    Thread.sleep(intervalMillis);
                }
            }
        }
    }

    private static Map<String, String> parseArgs(String[] args) {
        Map<String, String> values = new HashMap<>();
        Set<String> flags = new HashSet<>(Arrays.asList("--query-names"));
        for (int i = 0; i < args.length; i++) {
            String arg = args[i];
            if (flags.contains(arg)) {
                values.put(arg, Boolean.TRUE.toString());
                continue;
            }
            if (i + 1 >= args.length) {
                throw new IllegalArgumentException("Missing value for " + arg);
            }
            values.put(arg, args[++i]);
        }
        return values;
    }

    private static String required(Map<String, String> options, String key) {
        String value = options.get(key);
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException("Missing required argument: " + key);
        }
        return value;
    }

    private static ObjectName resolveXnioBean(MBeanServerConnection connection, String workerName) {
        try {
            List<String> patterns = List.of(
                String.format("org.xnio:type=Xnio,provider=*,worker=\"%s\"", workerName),
                String.format("jboss.xnio:type=Xnio,provider=*,worker=\"%s\"", workerName),
                String.format("*:type=Xnio,provider=*,worker=\"%s\"", workerName)
            );
            for (String pattern : patterns) {
                TreeSet<ObjectName> matches = new TreeSet<>((left, right) -> left.getCanonicalName().compareTo(right.getCanonicalName()));
                matches.addAll(connection.queryNames(new ObjectName(pattern), null));
                if (!matches.isEmpty()) {
                    return matches.first();
                }
            }
            return null;
        } catch (Exception ignored) {
            return null;
        }
    }

    private static Map<String, Object> readAttributes(MBeanServerConnection connection, ObjectName objectName, String[] attributes) {
        Map<String, Object> values = new HashMap<>();
        if (objectName == null) {
            return values;
        }
        try {
            AttributeList attributeList = connection.getAttributes(objectName, attributes);
            attributeList.asList().forEach(attribute -> values.put(attribute.getName(), attribute.getValue()));
        } catch (Exception ignored) {
            // Some containers or option combinations may not expose every MBean consistently.
        }
        return values;
    }

    private static String valueOf(Map<String, Object> values, String name) {
        Object value = values.get(name);
        return value == null ? "" : String.valueOf(value);
    }

    private static ObjectName objectName(String name) {
        try {
            return new ObjectName(name);
        } catch (Exception exception) {
            throw new IllegalArgumentException("Invalid ObjectName: " + name, exception);
        }
    }
}
