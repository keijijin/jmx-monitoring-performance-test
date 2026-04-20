package com.example.jmxpoc;

import java.io.BufferedWriter;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;

import javax.management.AttributeList;
import javax.management.MBeanServerConnection;
import javax.management.ObjectName;
import javax.management.remote.JMXConnector;
import javax.management.remote.JMXConnectorFactory;
import javax.management.remote.JMXServiceURL;

public final class LightweightOperationalMonitor {

    private static final String[] XNIO_ATTRIBUTES = {
        "WorkerPoolSize",
        "CoreWorkerPoolSize",
        "MaxWorkerPoolSize",
        "WorkerQueueSize",
        "IoThreadCount"
    };
    private static final String[] THREADING_ATTRIBUTES = {
        "ThreadCount",
        "PeakThreadCount",
        "DaemonThreadCount"
    };
    private static final String[] OPERATING_SYSTEM_ATTRIBUTES = {
        "ProcessCpuLoad",
        "SystemCpuLoad",
        "SystemLoadAverage"
    };
    private static final String[] GC_ATTRIBUTES = {
        "CollectionCount",
        "CollectionTime"
    };
    private static final ObjectName THREADING_BEAN = objectName("java.lang:type=Threading");
    private static final ObjectName OPERATING_SYSTEM_BEAN = objectName("java.lang:type=OperatingSystem");
    private static final ObjectName GC_BEAN_PATTERN = objectName("java.lang:type=GarbageCollector,*");

    private LightweightOperationalMonitor() {
    }

    public static void main(String[] args) throws Exception {
        Map<String, String> options = parseArgs(args);
        String serviceUrl = required(options, "--service-url");
        String username = options.get("--username");
        String password = options.get("--password");
        String workerName = options.getOrDefault("--worker-name", "XNIO-1");
        String httpUrl = options.getOrDefault("--http-url", "http://127.0.0.1:18080/test");
        Path output = Path.of(required(options, "--output"));
        int intervalMillis = Integer.parseInt(options.getOrDefault("--interval-millis", "30000"));
        int durationSeconds = Integer.parseInt(options.getOrDefault("--duration-seconds", "300"));
        boolean disableHttpProbe = Boolean.parseBoolean(options.getOrDefault("--disable-http-probe", "false"));

        Files.createDirectories(output.getParent());

        Map<String, Object> environment = new LinkedHashMap<>();
        if (username != null && !username.isBlank() && password != null) {
            environment.put(JMXConnector.CREDENTIALS, new String[] { username, password });
        }

        JMXServiceURL url = new JMXServiceURL(serviceUrl);
        try (
            JMXConnector connector = JMXConnectorFactory.connect(url, environment);
            BufferedWriter writer = Files.newBufferedWriter(output, StandardCharsets.UTF_8)
        ) {
            writer.write(
                "timestamp,elapsed_ms,"
                    + "xnio_object_name,xnio_worker_pool_size,xnio_core_worker_pool_size,xnio_max_worker_pool_size,xnio_worker_queue_size,xnio_io_thread_count,"
                    + "jvm_thread_count,jvm_peak_thread_count,jvm_daemon_thread_count,"
                    + "process_cpu_load,system_cpu_load,system_load_average,"
                    + "gc_collection_count,gc_collection_time_ms,"
                    + "http_status_code,http_latency_ms,http_error\n"
            );
            writer.flush();

            MBeanServerConnection connection = connector.getMBeanServerConnection();
            ObjectName xnioBean = resolveXnioBean(connection, workerName);
            Instant start = Instant.now();
            while (Duration.between(start, Instant.now()).getSeconds() < durationSeconds) {
                long elapsedMillis = Duration.between(start, Instant.now()).toMillis();
                Map<String, Object> xnioValues = readAttributes(connection, xnioBean, XNIO_ATTRIBUTES);
                Map<String, Object> threadingValues = readAttributes(connection, THREADING_BEAN, THREADING_ATTRIBUTES);
                Map<String, Object> operatingSystemValues = readAttributes(connection, OPERATING_SYSTEM_BEAN, OPERATING_SYSTEM_ATTRIBUTES);
                GarbageCollectorSnapshot gcSnapshot = readGarbageCollectors(connection);
                HttpProbeResult httpProbe = disableHttpProbe ? HttpProbeResult.disabled() : probe(httpUrl);

                writer.write(String.join(",",
                    Instant.now().toString(),
                    String.valueOf(elapsedMillis),
                    csv(xnioBean == null ? "" : xnioBean.getCanonicalName()),
                    csv(valueOf(xnioValues, "WorkerPoolSize")),
                    csv(valueOf(xnioValues, "CoreWorkerPoolSize")),
                    csv(valueOf(xnioValues, "MaxWorkerPoolSize")),
                    csv(valueOf(xnioValues, "WorkerQueueSize")),
                    csv(valueOf(xnioValues, "IoThreadCount")),
                    csv(valueOf(threadingValues, "ThreadCount")),
                    csv(valueOf(threadingValues, "PeakThreadCount")),
                    csv(valueOf(threadingValues, "DaemonThreadCount")),
                    csv(normalizeDouble(operatingSystemValues.get("ProcessCpuLoad"))),
                    csv(normalizeDouble(operatingSystemValues.get("SystemCpuLoad"))),
                    csv(normalizeDouble(operatingSystemValues.get("SystemLoadAverage"))),
                    csv(String.valueOf(gcSnapshot.collectionCount())),
                    csv(String.valueOf(gcSnapshot.collectionTimeMillis())),
                    csv(httpProbe.statusCode()),
                    csv(httpProbe.latencyMillis()),
                    csv(httpProbe.error())));
                writer.newLine();
                writer.flush();
                Thread.sleep(intervalMillis);
            }
        }
    }

    private static Map<String, String> parseArgs(String[] args) {
        Map<String, String> values = new HashMap<>();
        Set<String> flags = new HashSet<>(Arrays.asList("--disable-http-probe"));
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

    private static ObjectName resolveXnioBean(MBeanServerConnection connection, String workerName) throws Exception {
        Set<ObjectName> candidates = connection.queryNames(
            new ObjectName(String.format("*:type=Xnio,provider=*,worker=\"%s\"", workerName)),
            null
        );
        return candidates.stream()
            .sorted((left, right) -> left.getCanonicalName().compareTo(right.getCanonicalName()))
            .findFirst()
            .orElse(null);
    }

    private static Map<String, Object> readAttributes(
        MBeanServerConnection connection,
        ObjectName objectName,
        String[] attributes
    ) {
        Map<String, Object> values = new LinkedHashMap<>();
        if (objectName == null) {
            return values;
        }
        try {
            AttributeList attributeList = connection.getAttributes(objectName, attributes);
            attributeList.asList().forEach(attribute -> values.put(attribute.getName(), attribute.getValue()));
        } catch (Exception ignored) {
            // Some attributes can be absent depending on the runtime and container flavor.
        }
        return values;
    }

    private static GarbageCollectorSnapshot readGarbageCollectors(MBeanServerConnection connection) throws Exception {
        long collectionCount = 0L;
        long collectionTimeMillis = 0L;
        for (ObjectName objectName : connection.queryNames(GC_BEAN_PATTERN, null)) {
            Map<String, Object> values = readAttributes(connection, objectName, GC_ATTRIBUTES);
            collectionCount += parseLong(values.get("CollectionCount"));
            collectionTimeMillis += parseLong(values.get("CollectionTime"));
        }
        return new GarbageCollectorSnapshot(collectionCount, collectionTimeMillis);
    }

    private static HttpProbeResult probe(String httpUrl) {
        Instant start = Instant.now();
        try {
            HttpURLConnection connection = (HttpURLConnection) URI.create(httpUrl).toURL().openConnection();
            connection.setRequestMethod("GET");
            connection.setConnectTimeout(2000);
            connection.setReadTimeout(5000);
            int statusCode = connection.getResponseCode();
            long latencyMillis = Duration.between(start, Instant.now()).toMillis();
            return new HttpProbeResult(String.valueOf(statusCode), String.valueOf(latencyMillis), "");
        } catch (IOException exception) {
            long latencyMillis = Duration.between(start, Instant.now()).toMillis();
            return new HttpProbeResult("", String.valueOf(latencyMillis), exception.getClass().getSimpleName());
        }
    }

    private static long parseLong(Object value) {
        if (value == null) {
            return 0L;
        }
        if (value instanceof Number number) {
            return number.longValue();
        }
        return Long.parseLong(String.valueOf(value));
    }

    private static String valueOf(Map<String, Object> values, String name) {
        Object value = values.get(name);
        return value == null ? "" : String.valueOf(value);
    }

    private static String normalizeDouble(Object value) {
        if (!(value instanceof Number number)) {
            return value == null ? "" : String.valueOf(value);
        }
        double numericValue = number.doubleValue();
        return numericValue < 0 ? "" : String.format("%.6f", numericValue);
    }

    private static String csv(String value) {
        if (value == null) {
            return "";
        }
        if (!value.contains(",") && !value.contains("\"")) {
            return value;
        }
        return "\"" + value.replace("\"", "\"\"") + "\"";
    }

    private static ObjectName objectName(String name) {
        try {
            return new ObjectName(name);
        } catch (Exception exception) {
            throw new IllegalArgumentException("Invalid ObjectName: " + name, exception);
        }
    }

    private record GarbageCollectorSnapshot(long collectionCount, long collectionTimeMillis) {
    }

    private record HttpProbeResult(String statusCode, String latencyMillis, String error) {
        private static HttpProbeResult disabled() {
            return new HttpProbeResult("", "", "");
        }
    }
}
