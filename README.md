# JMX Monitoring Performance Test

Spring Boot + Apache Camel + Undertow で構成した最小アプリケーションを用いて、JMX 監視および EQE 統計有効化が性能へ与える影響を評価する PoC です。

本リポジトリでは、以下をまとめて管理しています。

- PoC 用サンプルアプリケーション
- `wrk` ベースの自動ベンチマーク実行スクリプト
- JMX ポーリング補助プログラム
- 検証結果
- 技術レポート

## 概要

比較対象は次の 4 パターンです。

- `A`: JMX OFF / EQE OFF
- `B`: JMX ON / EQE OFF
- `C`: JMX ON / EQE ON / 低頻度 JMX 取得
- `D`: JMX ON / EQE ON / 高頻度 JMX 取得

最終的な検証条件は以下です。

- 同時接続数: `200`
- 試験時間: `300` 秒
- 繰り返し回数: `10` 回 / パターン
- 負荷ツール: `wrk`

## リポジトリ構成

- `src/`: PoC 用 Camel / Spring Boot アプリケーション
- `tools/run_poc.py`: ベンチマーク自動実行スクリプト
- `tools/wrk_report.lua`: `wrk` の結果を JSON 化する補助スクリプト
- `doc/PoC手順.md`: 検証手順書
- `doc/EQE依存確認.md`: `BusyWorkerThreadCount` と XNIO MBean の再現確認
- `doc/EQE非依存監視設計.md`: EQE非依存監視の設計方針
- `doc/監視方式比較レポート.md`: EQE監視とEQE非依存監視の性能比較
- `doc/EQE非依存監視実装手順.md`: EQE非依存監視の実装手順
- `doc/監視ノウハウガイド.md`: 相関監視で状態判断するための運用ガイド
- `doc/検証プラン.md`: 検証プラン
- `doc/検証レポート.md`: 最終レポート
- `results-wrk-10-timeout1s/`: 最終検証結果

## 前提条件

- macOS または Linux
- Java 21
- Maven 3.9 以降
- `wrk`

`wrk` が未導入の場合の例:

```bash
brew install wrk
```

## ビルド

```bash
mvn clean package
```

実行 Jar は `target/jmx-monitoring-performance-test-1.0-SNAPSHOT.jar` に生成されます。

JMX の MBean 列挙と `BusyWorkerThreadCount` の確認だけを行いたい場合は、検証用 CLI `com.example.jmxpoc.JmxMBeanInspector` も利用できます。実行例と確認結果は `doc/EQE依存確認.md` に記載しています。

EQE非依存監視を試したい場合は、`com.example.jmxpoc.LightweightOperationalMonitor` を利用できます。実行例と実測結果は `doc/EQE非依存監視設計.md` に記載しています。

EQE 監視と EQE非依存監視の性能差を比較したい場合は、`tools/run_monitoring_comparison.py` を利用できます。比較結果は `doc/監視方式比較レポート.md`、実装手順は `doc/EQE非依存監視実装手順.md` に記載しています。

監視項目の意味や、どのメトリクスをどう組み合わせて状態判断するかを整理したい場合は `doc/監視ノウハウガイド.md` を参照してください。

## ベンチマーク実行

最終検証と同等条件で実行する例です。

```bash
python3 tools/run_poc.py \
  --repeat-count 10 \
  --duration-seconds 300 \
  --concurrency 200 \
  --wrk-threads 8 \
  --wrk-timeout-seconds 1 \
  --results-dir results-wrk-10-timeout1s \
  --report-path doc/検証レポート.md
```

主なオプションは以下です。

- `--repeat-count`: 各パターンの繰り返し回数
- `--duration-seconds`: 1 回あたりの試験時間
- `--concurrency`: `wrk` の同時接続数
- `--wrk-threads`: `wrk` のスレッド数
- `--wrk-timeout-seconds`: `wrk` のソケット / リクエストタイムアウト
- `--results-dir`: 結果出力先
- `--report-path`: レポート出力先

## 主要な成果物

最終成果物は以下です。

- レポート: `doc/検証レポート.md`
- 集計サマリ: `results-wrk-10-timeout1s/summary.csv`
- 実行明細: `results-wrk-10-timeout1s/all-runs.csv`
- グラフ: `results-wrk-10-timeout1s/rps.svg`, `results-wrk-10-timeout1s/cpu.svg`

パターン別・実行単位の詳細は以下に出力されます。

- `results-wrk-10-timeout1s/pattern-*/run-*`

各 `run-*` には次のようなファイルが含まれます。

- `app.log`: アプリ起動ログ
- `wrk.log`: `wrk` 生ログ
- `load.json`: 負荷結果サマリ
- `cpu.csv`: CPU サンプリング結果
- `gc.txt`: GC 統計
- `jmx.csv`: JMX 取得結果 (`C`, `D` のみ)

## この PoC の読み方

内容確認時は、まず `doc/検証レポート.md` の以下を見ると全体像を把握しやすいです。

- `## 3. 比較結果`
- `## 4. 評価`
- `## 6. 結論`
- `## 7. 推奨事項`

今回の最終結論は、要約すると以下です。

- JMX 有効化そのものの影響は軽微
- 追加統計や監視方法によっては性能影響が顕在化する
- 本番では取得対象と取得頻度を必要最小限に絞るべき

## 補足

- 本プロジェクトは PoC 目的のため、結果ファイルも一部リポジトリに含めています。
- 中間生成物や一時成果物は `.gitignore` で除外しています。
