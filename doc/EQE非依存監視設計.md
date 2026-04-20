# EQE非依存監視設計

## 1. 判断

本 PoC で検討した EQE非依存監視の方針は、常設監視の構成として妥当である。

- `BusyWorkerThreadCount` を本番常設監視の必須指標から外す
- XNIO の軽量指標、JVM / OS 指標、HTTP 応答指標を組み合わせた相関監視に寄せる
- EQE は常設監視ではなく、障害解析時の診断オプションとして扱う

ただし、そのまま採用する場合は 2 点だけ補正が必要である。

1. 本環境で観測できた XNIO MBean は `jboss.xnio` ではなく `org.xnio` 配下である。
2. 実際に取得できる属性名は抽象表現の `WorkerThreadCount` / `MaxThreads` ではなく、
   `WorkerPoolSize` / `CoreWorkerPoolSize` / `MaxWorkerPoolSize` / `WorkerQueueSize` / `IoThreadCount`
   であった。

## 2. 採用方針

本 PoC では、EQE非依存監視の常設監視構成を以下とする。

### 2.1 XNIO の入口監視

- `org.xnio:type=Xnio,...` の `WorkerPoolSize`
- `org.xnio:type=Xnio,...` の `CoreWorkerPoolSize`
- `org.xnio:type=Xnio,...` の `MaxWorkerPoolSize`
- `org.xnio:type=Xnio,...` の `WorkerQueueSize`
- `org.xnio:type=Xnio,...` の `IoThreadCount`

### 2.2 JVM / OS 監視

- `java.lang:type=Threading` の `ThreadCount`
- `java.lang:type=Threading` の `PeakThreadCount`
- `java.lang:type=Threading` の `DaemonThreadCount`
- `java.lang:type=OperatingSystem` の `ProcessCpuLoad`
- `java.lang:type=OperatingSystem` の `SystemCpuLoad`
- `java.lang:type=OperatingSystem` の `SystemLoadAverage`
- `java.lang:type=GarbageCollector,*` の `CollectionCount`
- `java.lang:type=GarbageCollector,*` の `CollectionTime`

### 2.3 業務影響の確認

サンプル実装では簡易的に HTTP プローブを追加し、以下を取得する。

- HTTP ステータスコード
- HTTP 応答時間

本番設計ではこれに加え、以下を監視対象にするのが望ましい。

- RPS
- P95 / P99
- 5xx 件数
- タイムアウト件数
- Camel ルート単位の処理件数、失敗件数

## 3. 実装

追加クラス:

- `com.example.jmxpoc.LightweightOperationalMonitor`

役割:

- EQE を使わず、XNIO / JVM / OS / HTTP 応答を 1 つの CSV に定期記録する
- XNIO の MBean は `*:type=Xnio,provider=*,worker="XNIO-1"` から自動解決する
- `BusyWorkerThreadCount` に依存しない監視サンプルを提供する

## 4. 実行例

### 4.1 アプリ起動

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

### 4.2 EQE非依存監視の取得

```bash
java -cp target/classes com.example.jmxpoc.LightweightOperationalMonitor \
  --service-url service:jmx:rmi:///jndi/rmi://127.0.0.1:9999/jmxrmi \
  --output target/no63-verify/lightweight-idle.csv \
  --interval-millis 1000 \
  --duration-seconds 5
```

### 4.3 負荷中の取得

```bash
wrk -t4 -c100 -d10s http://127.0.0.1:18080/test
```

別端末で:

```bash
java -cp target/classes com.example.jmxpoc.LightweightOperationalMonitor \
  --service-url service:jmx:rmi:///jndi/rmi://127.0.0.1:9999/jmxrmi \
  --output target/no63-verify/lightweight-load.csv \
  --interval-millis 1000 \
  --duration-seconds 6
```

## 5. 実測結果

### 5.1 アイドル時

`target/no63-verify/lightweight-idle.csv` では、以下を確認できた。

- `xnio_worker_pool_size` は `0` または `1`
- `xnio_worker_queue_size` は `0`
- `jvm_thread_count` は `25` から `26`
- `process_cpu_load` はほぼ `0`
- `http_status_code=200`
- `http_latency_ms` は `11` から `47` ms

抜粋:

```text
timestamp,...,xnio_worker_pool_size,...,xnio_worker_queue_size,...,jvm_thread_count,...,process_cpu_load,...,http_status_code,http_latency_ms
2026-04-20T00:49:31.882124Z,...,0,...,0,...,25,...,0.000000,...,200,47
2026-04-20T00:49:32.919601Z,...,1,...,0,...,26,...,0.012475,...,200,11
```

### 5.2 負荷時

`wrk -t4 -c100 -d10s` 実行時の `target/no63-verify/lightweight-load.csv` では、以下を確認できた。

- `xnio_worker_pool_size=96`
- `xnio_worker_queue_size=4` まで上昇
- `jvm_thread_count=121`
- `process_cpu_load` は `0.02` から `0.05` 台へ上昇
- `gc_collection_count` / `gc_collection_time_ms` も増加
- `http_status_code=200` を維持
- `http_latency_ms` は `12` から `18` ms

抜粋:

```text
timestamp,...,xnio_worker_pool_size,...,xnio_worker_queue_size,...,jvm_thread_count,...,process_cpu_load,...,gc_collection_count,gc_collection_time_ms,http_status_code,http_latency_ms
2026-04-20T00:49:45.769398Z,...,96,...,4,...,121,...,0.037944,...,18,36,200,18
2026-04-20T00:49:48.841157Z,...,96,...,4,...,121,...,0.054444,...,21,41,200,12
```

対応する負荷結果:

- `Requests/sec: 8200.55`
- 平均レイテンシ: `12.18ms`

## 6. 監視判定の組み立て

常設監視では、単一メトリクスではなく次の組み合わせで判定する。

- `xnio_worker_queue_size` の上昇
- `process_cpu_load` や `jvm_thread_count` の上昇
- HTTP 応答時間の悪化
- HTTP ステータス異常やログ上のタイムアウト

この組み合わせにより、`BusyWorkerThreadCount` がなくても
**Undertow ワーカー逼迫の疑いと、業務影響の有無を運用上十分に判断できる**
ことをサンプル上でも確認できた。

## 7. 結論

本構成は、常設監視の候補として採用可能と判断する。

本環境では、EQE を使わずとも `org.xnio` の軽量指標と JVM / OS / HTTP 応答の相関監視で、
運用監視として十分成立する。
したがって、以下の構成を推奨する。

- 常時監視: XNIO 軽量指標 + JVM / OS 指標 + アプリ応答指標 + エラーログ
- 障害解析時のみ追加: EQE 統計、詳細 JMX 調査、スレッドダンプ
