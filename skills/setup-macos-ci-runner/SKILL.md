---
name: setup-macos-ci-runner
description: 管理者ユーザー側から macOS の CI 用標準ユーザー、必要ツール、リポジトリ用 GitHub self-hosted runner、GUI ログイン時の自動起動、電源・ユーザー設定を構築する。既存 CI ユーザーへの別リポジトリ用 Runner 追加、offline 診断、安全な途中再開、既存 Runner への復旧補助 LaunchAgent 追加にも使う。Runner の更新障害復旧・移設・削除や、通常のアプリ開発には使わない。
---

# macOS CI Runner の構築

管理者側から構築を進め、CI ユーザーは初回 GUI・権限設定後、ログアウトせずログインを維持するだけで運用できる状態にする。対象 Mac と GitHub リポジトリに合わせて入力を確認し、このスキルに付属する手順とヘルパーを使う。

## 基本方針

- 自分で管理する信頼できる private リポジトリでは、既存の安全な CI 標準ユーザーの共用を基本候補にする。ユーザー名は決め打ちせず実行先で検出する。権限・秘密情報を分ける必要があるときは新ユーザーを選ぶ。同じ UID の Runner は同じ信頼境界に属する。
- リポジトリ単位で Runner の配置・登録・service label・作業領域を分ける。Mac 全体の自動排他は導入しない。担当者が重いビルド・Simulator テストの重複を調整し、競合による遅延・タイムアウト・失敗は起こり得るものとする。
- 管理者の GitHub 認証、SSH、Apple Account、署名・Keychain は CI へ渡さない。CI を管理者にせず、passwordless sudo を付けない。パスワードはローカルの非表示プロンプトだけで入力する。
- Xcode・Simulator runtime は Mac 共通の導入済み環境を確認して利用する。不足時は管理者側の導入を案内する。CI ユーザーに日常的な手動セットアップや通常開発を要求しない。
- password 要求設定は実行先の現在値の読み取り・記録だけとし、その値を維持する。新規 CI ユーザーは OS の初期値を使う。ディスプレイ消灯・password 要求・実画面ロックは分け、GUI テストで問題がある場合に必要範囲を調査する。
- AC 接続時の本体の自動スリープ防止を構築対象に含める。設定の scope と変更前後を記録する。バッテリー・ディスプレイ・個人ユーザーのロックを一括変更しない。FileVault を維持し自動ログインは設定しない。
- 現在観測した値、原本で検証済みの範囲、記録だけの過去結果、未確認を区別する。バージョン・パス・設定値は実行先で確認する。
- 構築完了は CI に GUI ログイン後、ログアウトせず高速ユーザー切替で管理者に戻り、元の Codex チャットから管理者の認証で、構築時に控えたリポジトリと Runner ID が `online` かつ `busy: false` と確認できた時点。代表ジョブ・GUI テストは別の任意確認とする。ロック条件比較や password 要求の変更は通常手順から外し、将来の明示依頼時だけ別計画として扱う。
- 通常の Runner 自動更新は有効のまま使う。更新障害の復旧、構成変更を伴う更新、別 Mac への移設、Runner・OS ユーザーの削除は初版の対象外。

## 進め方

1. [構築・診断手順](references/setup.md) の「最初の一括確認」に従う。構築前に CI ユーザー短名と GitHub host/owner/repo を本人へ明示して確認し、回答を待つ。remote・命名規則・衝突しない候補は本人の選択の代わりにしない。「このリポジトリ」も具体的な host/owner/repo を提示して確認する。同じ構築について本人が具体値を指定・了承済みなら再質問せず、その発言を根拠に記録する。ほかの選択・不足情報も最初にまとめて尋ねる。未回答の間は読取・候補整理までとし、ユーザー作成・配置・token 発行・Runner 登録・設定変更を始めない。計画だけの依頼では読取と計画までで止める。
2. Runner の用途や「信頼していますか」を定型質問にせず、通常の構築はジョブを受け取れる状態まで進める。同手順の安全対策と信頼境界・既存構成の調査は省略せず、具体的な懸念が見つかった場合だけ対応案を添えて確認する。変更対象・設定値・人が行う GUI 操作を具体化する。構築依頼で許可された作業は進める。認証が必要なときは、開く直前のチャットでは、ローカル Terminal が自動で開くので画面の案内に沿って操作するよう伝える。認証の理由と macOS の許可ダイアログへの対応は、該当する操作の直前に Terminal で表示する。実行権限の制約は迂回しない。
3. OS ユーザー準備とリポジトリ専用登録を分けて実施する。既存パス・登録を上書きせず、途中成功したものを確認して再開する。root は CI 所有領域内へ書き込まず、CI UID に降格して配置する。
4. 電源・必要なユーザー設定・LaunchAgent を構築する。password 要求設定は [session と設定の読み取り](references/session-settings.md) に従い、現在値の読取・記録だけを行って既存値を維持する。この項目の変更・復元試験は通常構築に含めない。初回 GUI ログイン・必要な権限操作は、同手順の案内例に沿って依頼する。macOS の初期設定と Apple Account サインインのスキップを案内し、ログアウトせず管理者へユーザー切替して戻るよう伝える。再起動後も FileVault の解除と CI の GUI 再ログインが必要。
5. `scripts/check_runner.py` で正確な Runner ID の完了条件を確認する。失敗時は同手順の診断・再開へ進む。API 認証/観測失敗を offline と断定せず、busy を構築失敗として再登録しない。継続不能なら成功工程と残条件を報告する。

## 復旧補助サービスの追加

日常の管理者認証を不要にする補助の設置が依頼範囲なら、[復旧補助の設置・検証](references/recovery-service.md) に従う。既存 Runner へ補助だけ追加できる。先に CI UID の Python 実体と GUI context、呼出 UID、固定対象を確認し、初回認証で限定配置する。実 Runner の再起動・古い CI のキャンセル・PR の CI 開始確認は `recover-macos-ci-runner` の責務。スキル作成や補助設置の試験として実 Runner を再起動しない。

## 付属ヘルパー

全て Python 3.9 以降の標準ライブラリだけを使用する。実行先で利用可能な Python を確認し、`"$PYTHON" "$SCRIPTS/inspect_host.py"` のように Python 実体とスクリプトの絶対パスを指定する。`SCRIPTS` はインストールしたこのスキルの `scripts` ディレクトリ。Python 自体が無ければ管理者側での導入を案内する。通常のヘルパーは root で実行しない。初回の限定 bundle 配置専用 `install_recovery.py` だけはローカル認証後の root で動かし、CI home や runner service は操作しない。

- `scripts/inspect_host.py`：許可したホスト情報だけを読む。`--ci-user` で既存アカウントの基本情報を追加。sudo・設定変更はしない。権限不足は未確認として扱う。
- `scripts/render_launchagent.py`：検証した入力から plist を標準出力へ生成する。ファイル配置・起動は行わない。CI home 内の新規配置用。既存の外部 tool cache は手順書の別経路で確認し、無断移設しない。
- `scripts/check_runner.py`：管理者の `gh` を使い、指定 host/repository/ID を GET で確認する。`--expected-name` と必要な `--expected-label` も照合する。終了コード 0 は完了条件成立、1 は待機条件未達、2 は入力・API・応答の不整合。
- `scripts/inspect_session.py`：現在の UID と audit/security session、限定した screenLock status を読み取る。parse 成功だけで GUI 設定と一致したとせず、実 lock は常に別観測とする。
- `scripts/test_session.py`：session 観測と status parser の単体・mock 検証。設定変更を行わない。
- `scripts/test_helpers.py`：ローカルの単体・mock 検証。実ユーザー作成・登録・OS 設定・実ジョブ実行は行わない。

- `scripts/render_recovery.py`：固定対象の補助 config/plist/manifest を標準出力へ生成する。
- `scripts/install_recovery.py`：初回認証後、固定の root 所有 bundle と CI runtime だけを配置する。既存差分は上書きしない。
- `scripts/recovery_service.py`：CI GUI の独立 LaunchAgent。peer UID を認証し、固定対象の status/logs/restart だけを扱う。
- `scripts/check_recovery.py`：許可元から status/logs を読み、認証と限定観測の可否を確認する。再起動しない。
- `scripts/test_recovery_service.py` と `scripts/test_recovery_install.py`：ローカルの単体・模擬 IPC 試験。実 Runner や本番配置を操作しない。

## ローカル試験

通常ユーザーの macOS で `"$PYTHON" -B -m unittest discover -s "$SCRIPTS" -p 'test_*.py'` を実行する。名前付き UNIX socket の試験にはその作成が許された環境と、短い絶対パスの書込可能な一時ディレクトリが必要。システムの一時ディレクトリを使う。場所を指定する場合はコマンド単位の `TMPDIR` で渡し、socket のファイル名を含めて 103 バイト以下になるようにする。
