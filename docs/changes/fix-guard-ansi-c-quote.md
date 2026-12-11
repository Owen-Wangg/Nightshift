### Guard parses bash ANSI-C quoting with an escaped single quote

The guard tokenizer now follows bash's `$'...'` rules, so `$'it\'s'` no longer fails closed with an unterminated-quote error. Escapes such as `\x2f`, `\x41` and octal are decoded before the checks, so a protected path or `KIRO_API_KEY` spelled with them is still blocked.
