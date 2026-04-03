# X自動運用システム (Multi-Agent X Operation System)
プロジェクト要件定義・アーキテクチャ設計書

## 1. プロジェクト概要
複数のX（旧Twitter）アカウントを、AIエージェントで完全自動・自律運用するシステム。
PM Agentが全アカウントのデータからナレッジを抽出・統括し、各Account Agentがアカウント個別の運用（投稿・リプ・反省）を担う。
**「コスト最小化」「API制限の回避」「シャドウバン対策」**をシステムレベルで組み込んだ堅牢なアーキテクチャを構築する。

## 2. ディレクトリ構成
```text
/
├── AGENTS.md                   # 本ドキュメント（AIへのコンテキスト指示書）
├── .env                        # APIキー（gitignore必須）
├── requirements.txt            # 依存パッケージ
├── main.py                     # 非同期スケジューラー起動エントリポイント
├── accounts/                   # アカウントごとの初期設計ファイル
│   └── {account_id}/
│       ├── profile.md          # アカウント設計・方針
│       ├── competitors.md      # 競合分析レポート
│       ├── rules.md            # 禁止事項・ルール
│       └── kpi.md              # KPI設定
├── media/                      # 投稿用メディア（gitignore）
│   └── {account_id}/
│       ├── images/             # 未使用画像
│       ├── videos/             # 未使用動画
│       └── used/               # 投稿済み（使用済み）メディアを移動
├── logs/                       # AIエージェント間の議事録・ログ
│   ├── daily/                  # 日次反省ログ
│   └── weekly/                 # 週次MTG議事録
├── agents/                     # コアロジック層
│   ├── pm_agent.py             # PM Agent（全体統括・方針決定）
│   ├── account_agent.py        # Account Agent（個別運用・生成）
│   └── ai_client.py            # AIプロバイダークライアント（API通信・要約処理）
├── services/                   # 外部連携層
│   ├── twitter_cli.py          # twitter-cliラッパー（取得・検索用）
│   ├── x_api.py                # X API v2ラッパー（確実な投稿・メディア用）
│   ├── scheduler.py            # APScheduler (AsyncIOScheduler) 実装
│   └── tools.py                # データフィルタリング・整形ユーティリティ
├── db/                         # データ層
│   ├── supabase_client.py      # Supabaseクライアント（非同期）
│   └── schema.sql              # 初期DB構築用SQL
└── dashboard/                  # UI層
    ├── app.py                  # FastAPI
    └── templates/              # Jinja2 テンプレート
3. 技術スタック・インフラ
言語: Python 3.11+
DB: Supabase (PostgreSQL)
スケジューラ: APScheduler (AsyncIOScheduler) + asyncio
X操作 (取得系): twitter-cli (Cookie認証・無料枠)
X操作 (実行系): X API v2 (従量課金プラン対応・メディアアップロード対応)
Webダッシュボード: FastAPI + Jinja2 (localhost稼働)
4. データベース設計 (Supabase)
主要テーブルと制約の概要：
accounts: ユーザー名、表示名、フェーズ(shadowban_recovery / launch / growth)、禁止事項、設定など。
posts: AIが生成した投稿案。is_checked (PM確認済)、is_posted、メディアパス、エンゲージメント数。
knowledge: 仮説と検証結果。scope (global/specific)、confidence (hypothesis/mid/high)。※90日更新がないものは自動降格。
schedules: 投稿予約テーブル。scheduled_at の時間に達したらシステムが即時投稿を実行する。
notifications: エラー（Cookie切れ等）やシステム通知。ダッシュボードに表示。
ai_action_models: 【重要】 action_name, ai_provider (プルダウン用), ai_model (テキスト手入力用)。アクションごとに使用モデルを動的変更可能。
5. コスト最適化・API制限回避のルール（Codexへの厳守事項）
① AIトークンの徹底削減
出力の削減: AIへのシステムプロンプトの末尾には必ず 「挨拶や説明は一切不要。指定したJSONフォーマットのみを直接出力せよ」 と明記する。
入力の削減: twitter_cli で取得した検索結果やタイムライン情報はそのままAIに渡さない。Python側で「いいね〇〇以上の〇件」に絞り、不要なメタデータを削除する。
二段構えの要約: 大量の検索結果を読む際は、必ず最安モデル(Haiku/Flash等)で「3行要約」を行ってから、メインAI(Opus/Sonnet等)に渡す。
② 処理の非同期化と直列キューイング
6:00の一斉処理はAPIのRate Limitを引き起こすため禁止。
日次処理はアカウントごとに**キュー（直列）**で順番に処理する。
処理単位を分割する：1.データ取得 → 2.投稿・反省生成 → 3.PM確認 → 4.DBへスケジュール登録。途中でAPIエラーが起きても再開可能にする。
③ メディア管理の自動化
投稿完了後、システムは media/{account_id}/images/ にある該当ファイルを media/{account_id}/used/ に物理移動させる。
未使用画像が残り3枚以下になった場合、notifications テーブルに警告を書き込む。
6. ワークフロー詳細
日次サイクル（直列キューで実行）
シャドウバンチェック: CLIで検索。バン解除なら accounts のフェーズを更新。
実績取得: 2日前の投稿数値をCLIで取得。Pythonで集計・ソート。
反省と立案: Account Agentが結果を分析し、今日の反省・投稿内容・画像を決定。DBの posts と schedules に登録。
予約投稿の実行: スケジューラが schedules テーブルを毎分監視。scheduled_at を過ぎた未投稿データがあれば、X APIを叩いて即時投稿。メディアを used/ に移動。
週次サイクル（毎週月曜・日次処理後）
PM AgentとAccount Agentが週次データを元にテキストベースのMTGを実施。
PMがナレッジの確度（hypothesis -> mid -> high）を判定・昇格。
議事録を /logs/weekly/{date}/mtg.md に出力し、来週のKPIを設定。
リプライ監視・シャドウバン期の挙動
リプライ: CLIで毎時監視。新着があれば安価なモデルで返信生成 → X APIで即時送信。
シャドウバン期: 日次・週次処理をスキップ。同ジャンルへの「いいね（20回）」「RT（1回）」のみをランダムなインターバル（1〜3秒）を空けて実行。
7. コーディング規約 (Codexへの指示)
型ヒント (typing) をすべての関数・メソッドに付与すること。
外部との通信（DB、AI API、X API、CLI）はすべて非同期 (async/await) で実装すること。
エラーハンドリング: twitter_cli がCookie切れ (401 Error) を起こした場合、絶対にプロセスをクラッシュさせない。Exception をキャッチし、notifications にエラーログを書き込み、該当アカウントの処理のみスキップすること。
プロンプト等のマジックストリングは直接ロジック内に書かず、設定ファイルまたは定数として上部にまとめること。
