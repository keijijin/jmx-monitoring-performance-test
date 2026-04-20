# EQE非依存監視実装手順

## 1. 目的

EQE の `active-count` を常時有効化せず、低負荷な常設監視として以下を実装する。

- XNIO の軽量指標監視
- JVM / OS の基本メトリクス監視
- 業務影響の確認用メトリクス監視
- 障害解析時のみ EQE や詳細調査を追加する運用

本手順は、PoC で追加した `LightweightOperationalMonitor` をベースに、
EQE非依存監視を実装・適用する際の作業順をまとめたものである。

## 2. 実装方針

### 2.1 常時監視に含めるもの

- `org.xnio:type=Xnio,...`
  - `WorkerPoolSize`
  - `CoreWorkerPoolSize`
  - `MaxWorkerPoolSize`
  - `WorkerQueueSize`
  - `IoThreadCount`
- `java.lang:type=Threading`
  - `ThreadCount`
  - `PeakThreadCount`
  - `DaemonThreadCount`
- `java.lang:type=OperatingSystem`
  - `ProcessCpuLoad`
  - `SystemCpuLoad`
  - `SystemLoadAverage`
- `java.lang:type=GarbageCollector,*`
  - `CollectionCount`
  - `CollectionTime`
- アプリ側
  - HTTP ステータス
  - HTTP 応答時間
  - 5xx 件数
  - タイムアウト件数
  - Camel ルート単位の処理件数、失敗件数

### 2.2 常時監視に含めないもの

- `-Djboss.threads.eqe.statistics.active-count=true`
- `BusyWorkerThreadCount` を得るためだけの EQE 統計常時有効化
- `queryNames` のような網羅的な MBean 探索の常用

### 2.3 障害解析時のみ追加するもの

- EQE 統計
- 詳細 JMX 調査
- スレッドダンプ
- ヒープダンプ

## 3. 前提確認

### 3.1 XNIO MBean の実ドメイン確認

環境により `jboss.xnio` ではなく `org.xnio` 配下に出るため、まず MBean 名を確認する。

```bash
java -cp target/classes com.example.jmxpoc.JmxMBeanInspector \
  --service-url service:jmx:rmi:///jndi/rmi://127.0.0.1:9999/jmxrmi \
  --username monitorRole \
  --password monitorSecret \
  --samples 1 \
  --interval-millis 1000
```

本 PoC 環境では、以下で取得できた。

```text
org.xnio:provider="nio",type=Xnio,worker="XNIO-1"
```

## 4. アプリ側の起動設定

### 4.1 常時監視向け JMX 起動

```bash
java \
  -Dcom.sun.management.jmxremote \
  -Dcom.sun.management.jmxremote.port=9999 \
  -Dcom.sun.management.jmxremote.rmi.port=9999 \
  -Djava.rmi.server.hostname=127.0.0.1 \
  -Dcom.sun.management.jmxremote.local.only=false \
  -Dcom.sun.management.jmxremote.ssl=false \
  -Dcom.sun.management.jmxremote.authenticate=true \
  -Dcom.sun.management.jmxremote.access.file=.runtime-monitoring-comparison/jmx/access.file \
  -Dcom.sun.management.jmxremote.password.file=.runtime-monitoring-comparison/jmx/password.file \
  -jar target/jmx-monitoring-performance-test-1.0-SNAPSHOT.jar
```

### 4.2 起動時に入れないもの

以下は常設監視では設定しない。

```bash
-Djboss.threads.eqe.statistics.active-count=true
```

## 5. EQE非依存監視の実装

### 5.1 サンプル実装

追加済みクラス:

- `com.example.jmxpoc.LightweightOperationalMonitor`

役割:

- XNIO / JVM / OS / HTTP 応答をまとめて取得する
- XNIO MBean を `*:type=Xnio,provider=*,worker="XNIO-1"` から自動解決する
- CSV として保存し、監視設計の検証に使えるようにする

### 5.2 実行例

```bash
java -cp target/classes com.example.jmxpoc.LightweightOperationalMonitor \
  --service-url service:jmx:rmi:///jndi/rmi://127.0.0.1:9999/jmxrmi \
  --username monitorRole \
  --password monitorSecret \
  --http-url http://127.0.0.1:18080/test \
  --output target/no63-verify/lightweight-monitor.csv \
  --interval-millis 30000 \
  --duration-seconds 300
```

### 5.3 出力項目

- `xnio_worker_pool_size`
- `xnio_core_worker_pool_size`
- `xnio_max_worker_pool_size`
- `xnio_worker_queue_size`
- `xnio_io_thread_count`
- `jvm_thread_count`
- `jvm_peak_thread_count`
- `jvm_daemon_thread_count`
- `process_cpu_load`
- `system_cpu_load`
- `system_load_average`
- `gc_collection_count`
- `gc_collection_time_ms`
- `http_status_code`
- `http_latency_ms`
- `http_error`

## 6. 監視判定の組み立て

常設監視では単一メトリクスではなく、以下の相関で判定する。

### 6.1 Undertow ワーカー逼迫の疑い

以下が同時に出る場合に疑う。

- `xnio_worker_queue_size` 上昇
- `xnio_worker_pool_size` が上限付近
- `process_cpu_load` 上昇
- `jvm_thread_count` 上昇
- 応答時間悪化

### 6.2 業務影響あり

以下が同時に出る場合は、利用者影響ありと判断する。

- `http_status_code` 異常
- 応答時間悪化
- 5xx 増加
- タイムアウト増加
- Camel ルート失敗件数増加

## 7. 監視間隔の推奨

### 7.1 常時監視

- JMX の軽量指標: `30秒` 以上
- HTTP / アプリ応答指標: 運用ポリシーに応じて `10秒` から `30秒`
- ログ監視: 常時

### 7.2 非推奨

- EQE 統計を常時有効化したままの短周期監視
- 多数 MBean の高頻度取得
- `queryNames` を含む定期探索

## 8. 導入手順

1. 対象環境で `JmxMBeanInspector` を使い、XNIO の実際の MBean ドメインと属性名を確認する。
2. JMX 認証方式と接続ポートを決める。
3. `LightweightOperationalMonitor` で PoC 環境の取得が成立することを確認する。
4. 監視間隔を `30秒` 以上で設定する。
5. HTTP 応答時間、エラー件数、ログ監視を合わせて設計する。
6. 本番同等条件で負荷試験を行い、RPS / レイテンシ / CPU / GC への影響を確認する。
7. 障害解析用の追加手順として、EQE 統計有効化とスレッドダンプ採取手順を別紙化する。

## 9. 検証手順

### 9.1 EQE非依存監視の単体確認

```bash
java -cp target/classes com.example.jmxpoc.LightweightOperationalMonitor \
  --service-url service:jmx:rmi:///jndi/rmi://127.0.0.1:9999/jmxrmi \
  --username monitorRole \
  --password monitorSecret \
  --http-url http://127.0.0.1:18080/test \
  --output target/no63-verify/lightweight-check.csv \
  --interval-millis 1000 \
  --duration-seconds 10
```

### 9.2 負荷時の確認

```bash
wrk -t4 -c100 -d10s http://127.0.0.1:18080/test
```

負荷中に `xnio_worker_queue_size`、`process_cpu_load`、`http_latency_ms` の変化を見る。

## 10. 関連資料

- `doc/EQE依存確認.md`
- `doc/EQE非依存監視設計.md`
- `doc/監視方式比較レポート.md`
- `doc/監視ノウハウガイド.md`
