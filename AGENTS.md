# Folio

- 日本語でコミュニケーションする。起動手順と外部通信の説明は README.md を参照する。
- app.py は API、library.py はデータ保存、worker.py は PDF 処理、metadata.py は外部の書誌照会、static/ は UI を担当する。
- IEEE Xplore と ACM Digital Library は、本人が保存した PDF を選択またはドロップして追加する。出版社サイトの PDF 自動取得やブラウザ拡張には依存しない。
- 個人名や個人番号を使った分類、認証情報、実ライブラリ、実論文をコミットしない。テストには合成データを使う。
- 変更後は README.md のテストを実行する。tests/verify_publisher_import.cjs は一時ライブラリの URL を FOLIO_TEST_URL で受け取り、Chrome と Playwright で追加と要約の手動ファイル選択を確認する。テスト用 URL をログに出さない。
- README.md と README.en.md、docs/guide.md と docs/guide.en.md は日英で操作手順と通信先の説明を揃える。docs/images/ に静止画と日英字幕付きの操作 GIF を置く。画像と GIF の更新時は合成データだけの環境で撮影し、トークン、保存先、実際の論文や個人情報が写っていないことを確認する。
