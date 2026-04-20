package com.example.jmxpoc;

import java.time.Instant;
import java.util.Arrays;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeSet;

import javax.management.AttributeList;
import javax.management.MBeanServerConnection;
import javax.management.ObjectName;
import javax.management.remote.JMXConnector;
import javax.management.remote.JMXConnectorFactory;
import javax.management.remote.JMXServiceURL;

public final class JmxMBeanInspector {

    private static final List<String> XNIO_ATTRIBUTES = Arrays.asList(
        "WorkerPoolSize",
        "BusyWorkerThreadCount",
        "IoThreadCount",
        "WorkerQueueSize"
    );

    private static final List<String> EQE_ATTRIBUTES = Arrays.asList(
        "ActiveCount",
        "QueueSize",
        "MaxThreads"
    );

    private JmxMBeanInspector() {
    }

    public static void main(String[] args) throws Exception {
        Map<String, String> options = parseArgs(args);
        String serviceUrl = required(options, "--service-url");
        String username = options.get("--username");
        String password = options.get("--password");
        String workerName = options.getOrDefault("--worker-name", "XNIO-1");
        int samples = Integer.parseInt(options.getOrDefault("--samples", "5"));
        int intervalMillis = Integer.parseInt(options.getOrDefault("--interval-millis", "1000"));

        Map<String, Object> environment = new LinkedHashMap<>();
        if (username != null && !username.isBlank() && password != null) {
            environment.put(JMXConnector.CREDENTIALS, new String[] { username, password });
        }

        JMXServiceURL url = new JMXServiceURL(serviceUrl);
        try (JMXConnector connector = JMXConnectorFactory.connect(url, environment)) {
            MBeanServerConnection connection = connector.getMBeanServerConnection();
            printDomains(connection);

            List<ObjectName> xnioBeans = querySorted(connection,
                String.format("*:type=Xnio,provider=*,worker=\"%s\"", workerName));
            List<ObjectName> eqeBeans = querySorted(connection,
                String.format("jboss.threads:type=thread-pool,name=\"%s\"", workerName));

            printBeanList("XNIO worker MBeans", xnioBeans);
            printBeanList("EQE thread-pool MBeans", eqeBeans);

            for (int i = 0; i < samples; i++) {
                System.out.println();
                System.out.println("Sample " + (i + 1) + "/" + samples + " @" + Instant.now());
                sampleBeans(connection, xnioBeans, XNIO_ATTRIBUTES);
                sampleBeans(connection, eqeBeans, EQE_ATTRIBUTES);
                if (i + 1 < samples) {
                    Thread.sleep(intervalMillis);
                }
            }
        }
    }

    private static Map<String, String> parseArgs(String[] args) {
        Map<String, String> values = new LinkedHashMap<>();
        for (int i = 0; i < args.length; i++) {
            String arg = args[i];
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

    private static void printDomains(MBeanServerConnection connection) throws Exception {
        TreeSet<String> domains = new TreeSet<>(Arrays.asList(connection.getDomains()));
        System.out.println("Domains:");
        for (String domain : domains) {
            if (domain.contains("xnio") || domain.contains("jboss")) {
                System.out.println("  - " + domain);
            }
        }
    }

    private static List<ObjectName> querySorted(MBeanServerConnection connection, String pattern) throws Exception {
        TreeSet<ObjectName> names = new TreeSet<>(Comparator.comparing(ObjectName::getCanonicalName));
        names.addAll(connection.queryNames(new ObjectName(pattern), null));
        return List.copyOf(names);
    }

    private static void printBeanList(String label, List<ObjectName> beanNames) {
        System.out.println();
        System.out.println(label + ":");
        if (beanNames.isEmpty()) {
            System.out.println("  (none)");
            return;
        }
        for (ObjectName beanName : beanNames) {
            System.out.println("  - " + beanName.getCanonicalName());
        }
    }

    private static void sampleBeans(
        MBeanServerConnection connection,
        List<ObjectName> beanNames,
        List<String> attributeNames
    ) throws Exception {
        if (beanNames.isEmpty()) {
            return;
        }
        String[] requestedNames = attributeNames.toArray(String[]::new);
        for (ObjectName beanName : beanNames) {
            Map<String, Object> values = readAttributes(connection, beanName, requestedNames);
            System.out.println("  " + beanName.getCanonicalName());
            for (String attributeName : attributeNames) {
                System.out.println("    " + attributeName + "=" + values.getOrDefault(attributeName, "<not-exposed>"));
            }
        }
    }

    private static Map<String, Object> readAttributes(
        MBeanServerConnection connection,
        ObjectName objectName,
        String[] attributes
    ) {
        Map<String, Object> values = new LinkedHashMap<>();
        try {
            AttributeList attributeList = connection.getAttributes(objectName, attributes);
            attributeList.asList().forEach(attribute -> values.put(attribute.getName(), attribute.getValue()));
        } catch (Exception exception) {
            values.put("<error>", exception.getClass().getSimpleName() + ": " + exception.getMessage());
        }
        return values;
    }
}
