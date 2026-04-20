# EQE依存確認

## 1. 目的

以下の回答内容を、サンプルプログラムで再現確認する。

- `-Djboss.threads.eqe.statistics.active-count=true` を無効化すると `BusyWorkerThreadCount` が `-1` になること
- XNIO の MBean が `jboss.xnio` ではなく `org.xnio` 配下に見えること
- `BusyWorkerThreadCount` は `jboss.threads` の `ActiveCount` に追随していること

## 2. 追加したサンプルプログラム

追加クラス:

- `com.example.jmxpoc.JmxMBeanInspector`

役割:

- JMX に接続してドメイン一覧を表示する
- `*:type=Xnio,provider=*,worker="XNIO-1"` を列挙する
- `jboss.threads:type=thread-pool,name="XNIO-1"` を列挙する
- XNIO / EQE の主要属性を複数回サンプリングする

## 3. ビルド

```bash
mvn -q -DskipTests package
```

## 4. 再現手順

### 4.1 EQE active-count 無効

```bash
java \
  -Dcom.sun.management.jmxremote \
  -Dcom.sun.management.jmxremote.port=9999 \
  -Dcom.sun.management.jmxremote.rmi.port=9999 \
  -Djava.rmi.server.hostname=127.0.0.1 \
  -Dcom.sun.management.jmxremote.local.only=true \
  -Dcom.sun.management.jmxremote.ssl=false \
  -Dcom.sun.management.jmxremote.authenticate=false \
  -jar target/jmx-monitoring-performance-test-1.0-SNAPSHOT.jar
```

別端末で確認:

```bash
java -cp target/classes com.example.jmxpoc.JmxMBeanInspector \
  --service-url service:jmx:rmi:///jndi/rmi://127.0.0.1:9999/jmxrmi \
  --samples 3 \
  --interval-millis 1000
```

確認結果:

- ドメイン一覧に `org.xnio` と `jboss.threads` が表示された
- XNIO の MBean は `org.xnio:provider="nio",type=Xnio,worker="XNIO-1"` で取得できた
- `BusyWorkerThreadCount=-1`
- `ActiveCount=-1`

抜粋:

```text
Domains:
  - jboss.threads
  - org.xnio

XNIO worker MBeans:
  - org.xnio:provider="nio",type=Xnio,worker="XNIO-1"

EQE thread-pool MBeans:
  - jboss.threads:name="XNIO-1",type=thread-pool

Sample 1/3
  org.xnio:provider="nio",type=Xnio,worker="XNIO-1"
    BusyWorkerThreadCount=-1
  jboss.threads:name="XNIO-1",type=thread-pool
    ActiveCount=-1
```

### 4.2 EQE active-count 有効

```bash
java \
  -Djboss.threads.eqe.statistics.active-count=true \
  -Dcom.sun.management.jmxremote \
  -Dcom.sun.management.jmxremote.port=10099 \
  -Dcom.sun.management.jmxremote.rmi.port=10099 \
  -Djava.rmi.server.hostname=127.0.0.1 \
  -Dcom.sun.management.jmxremote.local.only=true \
  -Dcom.sun.management.jmxremote.ssl=false \
  -Dcom.sun.management.jmxremote.authenticate=false \
  -jar target/jmx-monitoring-performance-test-1.0-SNAPSHOT.jar
```

別端末で確認:

```bash
java -cp target/classes com.example.jmxpoc.JmxMBeanInspector \
  --service-url service:jmx:rmi:///jndi/rmi://127.0.0.1:10099/jmxrmi \
  --samples 2 \
  --interval-millis 1000
```

確認結果:

- `BusyWorkerThreadCount=0`
- `ActiveCount=0`
- 無効時の `-1` が、有効化によって通常の数値に変わることを確認できた

抜粋:

```text
Sample 1/2
  org.xnio:provider="nio",type=Xnio,worker="XNIO-1"
    BusyWorkerThreadCount=0
  jboss.threads:name="XNIO-1",type=thread-pool
    ActiveCount=0
```

### 4.3 負荷時の確認

負荷コマンド:

```bash
wrk -t4 -c100 -d8s http://127.0.0.1:18080/test
```

負荷中に確認:

```bash
java -cp target/classes com.example.jmxpoc.JmxMBeanInspector \
  --service-url service:jmx:rmi:///jndi/rmi://127.0.0.1:10099/jmxrmi \
  --samples 12 \
  --interval-millis 500
```

確認結果:

- 負荷中のサンプルで `BusyWorkerThreadCount=96`
- 同時に `ActiveCount=96`
- `QueueSize=4` も一致

抜粋:

```text
Sample 1/12
  org.xnio:provider="nio",type=Xnio,worker="XNIO-1"
    WorkerPoolSize=96
    BusyWorkerThreadCount=96
    WorkerQueueSize=4
  jboss.threads:name="XNIO-1",type=thread-pool
    ActiveCount=96
    QueueSize=4
```

## 5. 確認できたこと

1. `BusyWorkerThreadCount=-1` は `EQE active-count` 無効時に再現した。
2. 同じ条件で `jboss.threads` 側の `ActiveCount` も `-1` だった。
3. `EQE active-count` を有効にすると、両者とも `0` または正の値になった。
4. 負荷中は `BusyWorkerThreadCount` と `ActiveCount` が同じ値で推移することを確認できた。
5. XNIO の MBean は本環境では `jboss.xnio` ではなく `org.xnio` 配下に登録されていた。

## 6. 結論

今回のサンプルプログラムによる確認結果から、以下の説明で問題ないと判断できる。

- `-Djboss.threads.eqe.statistics.active-count=true` 無効時に `BusyWorkerThreadCount` が `-1` となるのは実装上の挙動である
- `BusyWorkerThreadCount` は実質的に EQE の `ActiveCount` に依存している
- `BusyWorkerThreadCount` 同等の値を、`active-count` 無効のまま別 MBean から取得する代替手段は見当たらない
- JConsole では `jboss.xnio` に加えて `org.xnio` 配下も確認対象に含めるべきである

EQE を使わない代替監視の実装例と実測結果は `doc/代替監視設計.md` を参照。
