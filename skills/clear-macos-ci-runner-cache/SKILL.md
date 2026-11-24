---
name: clear-macos-ci-runner-cache
description: macOS の既存 GitHub self-hosted runner で、使用不在と再生成可能性を確認したキャッシュを全量削除する。容量の read-only preview、削除、保持物検証、元の起動状態への復帰と結果報告に使う。runner の構築・登録解除・更新や一般ユーザーの一括削除には使わない。
---

# macOS CI Runner のキャッシュ削除

依頼と現在の OS アカウント、runner 登録先、service を照合し、対象の Mac 上で特定できた単一 runner のキャッシュを扱う。CI ユーザー名や runner 名に既定値はない。

## 呼出と承認範囲

- 「キャッシュを削除」「$clear-macos-ci-runner-cache」の呼出は、定義済みキャッシュの削除と必要な対象 runner の一時停止・復帰を依頼したものとして扱う。呼出から完了までは、本人が他のチャット・投入者も含め push / dispatch 等の新規 CI 投入を控える保守時間とする。この了承を毎回質問し直さない。
- 「preview」「調査」「計画」「スキル作成」は削除の承認ではない。preview は runner を止めず、削除・保全移設・設定変更もせずに分類と容量を報告する。
- 実行中・待機中の CI、後続 self-hosted job を作り得る既存 workflow、使用中 process、投入停止が成立しない事情、観測不完全のいずれかがあれば、変更せず終了する。自動待機、job cancel、workflow dispatch、cron、常駐 helper を導入しない。

## 通常フロー

実行前に [削除手順](references/cache-deletion.md) を読む。付属 `scripts/cleanup_caches.py` を分類・manifest・削除・保持物照合に、`scripts/render_report.py` を JSON / Markdown report に使い、未対応の対象を即席の `rm` で補わない。helper は service 制御や GitHub の観測を代行しない。

1. 管理者側で非秘密の対象 identity、GitHub の run / job 全ページ、Listener / Worker と native 作業の利用状態、service の元状態を記録する。API や権限の失敗は idle と扱わない。
2. preview ならここで read-only の結果を返す。clean なら同一呼出内で manifest を作り、保守時間の前提と直前の利用状態を再照合して、必要な対象 service 一つだけを OS 標準操作で停止する。停止済みなら停止状態を維持する。
3. Listener 停止と Worker / 残留子孫 / 別作業の不在を確認する。停止時に job 開始を観測した場合は削除せず、元状態の復帰を優先し、停止の影響を報告する。
4. 停止後に再分類・再照合する。混在するログ・xcresult・coverage・失敗原本は、CI user 所有の既存 cache 外証跡保存先へ一覧・bytes・hash を照合して保全する。保全できない対象は保留する。`RUNNER_TEMP` の削除前に保全を終える。
5. 確認済みキャッシュを容量・経過日数の下限なしで削除する。helper は CI UID として実行し、owner / realpath / inode / 別 mount / symlink / 保護物との交差を再検査する。未知・共有・不可読は保留する。
6. 保持物を照合し、今回止めた service と今回変えた状態だけを元に戻す。成功・部分失敗・中断で復帰を試み、元から停止していた runner は起動しない。
7. path とカテゴリ別の削除量・残存量、保持 / 保留理由、保持物照合、停止復帰、`df` 空き容量の前後を JSON と Markdown へ残す。元 online の runner は online 復帰を確認する。削除・復帰・CI テストを別々に判定する。

## 削除の境界

「全量」は、使用不在と再生成可能性を確認できた cache 全量を意味する。対象には DerivedData の生成物、確認済み SwiftPM / Python / actions tool cache、完了済み CI の venv / build、request の `warm_state_namespace` で指定した廃止 warm state の生成物等を含める。詳細は reference の対象表に従う。Simulator は CI UID 所有で現行 prepare 経路により再作成可能と証明した UDID だけを扱う。

runner 登録・導入本体・更新領域、LaunchAgent、Keychain、Xcode / runtime、Git 作業コピー、素材・唯一の LFS 実体、証跡、warm state の evidence / salvages / recoveries / state は保持する。`Library/Caches` や Darwin user temp の包括削除はしない。同一 UID に複数 runner を発見したら、初版では共有 cache を安全に限定できないため clean は変更なしで終了する。

root は検証済みの必要な OS 操作だけに使い、CI 所有のコードを root で実行しない。管理者 GitHub 認証を CI へ渡さず、個人 home の deny ACL、CI home の権限、GUI 設定を変えない。秘密はローカル標準認証へ入力し、チャット・argv・環境変数・ログへ保存しない。

`du` 相当の論理 / 割当容量と `df` の実空き増分は別々に記録する。残した cache があれば部分削除とし、強制終了や電源断後の自動復帰を保証しない。次回 CI の初回 build は遅くなる。実削除や cold build 未実施の段階では、スキルの形式・fixture 検証だけで実運用成功と報告しない。
