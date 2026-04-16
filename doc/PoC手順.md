# ■ PoC手順書

## JMXおよびUndertowスレッド統計取得がCamelアプリケーションに与える影響評価

---

## 1. 目的

本PoCでは、以下のJavaオプションがCamel（Spring Boot + Undertow）アプリケーションの性能に与える影響を定量的に評価する。

* JMXリモート監視の有効化
* JBoss Threads（EnhancedQueueExecutor）の統計有効化

特に、以下の観点で影響を明確化する。

* 通常運用時の性能影響（JMX未接続／低頻度取得）
* 統計有効化によるオーバーヘッド
* 高頻度JMX取得による性能劣化リスク

---

## 2. 検証観点

本PoCでは、以下の観点を検証対象とする。

1. JMX有効化による影響有無
2. `jboss.threads.eqe.statistics.active-count` の影響
3. JMX取得頻度による影響差異
4. Undertowスレッド監視方法の妥当性（XNIO vs EQE）

---

## 3. 検証構成

### 3.1 システム構成

| 項目      | 内容                           |
| ------- | ---------------------------- |
| フレームワーク | Spring Boot + Apache Camel 4 |
| HTTPサーバ | Undertow                     |
| JDK     | Java 21                    |
| 実行環境    | RHEL / Mac / 任意VM            |
| 負荷ツール   | wrk / JMeter / k6            |

---

### 3.2 テストアプリケーション

以下の単純なCamelルートを使用する。

```java
from("undertow:http://0.0.0.0:8080/test")
    .process(exchange -> {
        Thread.sleep(10); // 疑似負荷
    })
    .setBody().constant("OK");
```

目的は以下：

* アプリ固有ロジックの影響を排除
* スレッド処理・キュー処理の影響を可視化

---

## 4. JVM起動パターン

以下の4パターンを比較する。

| パターン | JMX | EQE統計 | JMX取得 |
| ---- | --- | ----- | ----- |
| A    | OFF | OFF   | なし    |
| B    | ON  | OFF   | なし    |
| C    | ON  | ON    | 低頻度   |
| D    | ON  | ON    | 高頻度   |

---

### 4.1 JMX有効化オプション

```bash
-Dcom.sun.management.jmxremote
-Dcom.sun.management.jmxremote.port=9999
-Dcom.sun.management.jmxremote.ssl=false
-Dcom.sun.management.jmxremote.authenticate=true
-Dcom.sun.management.jmxremote.access.file=access.file
-Dcom.sun.management.jmxremote.password.file=password.file
```

---

### 4.2 EQE統計有効化

```bash
-Djboss.threads.eqe.statistics.active-count=true
```

---

## 5. 負荷試験条件

| 項目    | 設定値             |
| ----- | --------------- |
| 同時接続数 | 200〜500         |
| 試験時間  | 5分              |
| リクエスト | GET /test       |
| 負荷方式  | 一定負荷または最大スループット |

例（wrk）：

```bash
wrk -t8 -c300 -d300s http://localhost:8080/test
```

---

## 6. JMX取得シナリオ

### 6.1 通常パターン（推奨）

* 取得間隔：30秒
* 取得対象：必要最小限

---

### 6.2 高負荷パターン（問題再現）

* 取得間隔：1秒
* 実行内容：

  * `queryNames`
  * `getAttributes`

👉 意図：JMXによる性能劣化の再現

---

## 7. 取得対象MBean

### 7.1 Undertow（XNIO Worker）

```
jboss.xnio:type=Xnio,provider="nio",worker="XNIO-1"
```

主な属性：

* worker-thread-count
* busy-worker-thread-count
* io-thread-count

---

### 7.2 JBoss Threads（EQE）

```
jboss.threads:type=thread-pool,name="XNIO-1"
```

主な属性：

* active-count
* queue-size
* max-threads

---

## 8. 測定項目

以下を各パターンで取得する。

* スループット（RPS）
* 平均レスポンス時間
* P95 / P99
* CPU使用率
* GC発生状況

---

## 9. 評価方法

以下の観点で比較評価を行う。

### 9.1 性能差分

* A vs B → JMX影響
* B vs C → 統計影響
* C vs D → JMX取得影響（最重要）

---

### 9.2 判定基準

| 指標    | 判定基準         |
| ----- | ------------ |
| RPS   | ±5%以内 → 影響軽微 |
| レイテンシ | +10%以内 → 許容  |
| CPU   | +10%以内 → 許容  |

---

## 10. 想定結果

| ケース      | 想定結果   |
| -------- | ------ |
| JMX ONのみ | 影響ほぼなし |
| EQE統計 ON | 数％の差   |
| 高頻度JMX   | 明確な劣化  |

---

## 11. 考察ポイント

本PoCにより以下を明確化する。

* JMX自体は軽量である
* 真のリスクは「取得方法・頻度」にある
* EQE統計は通常業務に影響しない
* Undertowスレッド監視はXNIO MBeanが本筋

---

## 12. 結論（想定）

* JMX有効化およびEQE統計有効化による性能影響は軽微
* 業務影響は通常発生しない
* ただし、JMXの高頻度ポーリングは性能劣化要因となる

---

## 13. 推奨事項

1. JMX取得間隔は数十秒以上とする
2. 不要なMBean検索（queryNames）は避ける
3. 本番ではアクセス制御を必須とする
4. EQE統計は必要時のみ有効化する
5. Undertow監視はXNIO MBeanを優先する

---

## 14. 成果物

本PoCの結果として以下を作成する。

* 比較結果表（A〜D）
* 性能グラフ（RPS / CPU）
* 設計判断資料（採用可否）

---

## ■ 最終コメント

この手順書は、単なる検証ではなく、

**「顧客に対して監視設計の妥当性を説明するためのエビデンス作成」**

を目的としたものです。
