#!/bin/bash
# Живая проверка исправленного шаблона direct_media + сравнение со старым.
ep=$(docker exec scc-asterisk asterisk -rx "pjsip show endpoint acme-test-2001" 2>&1)

if echo "$ep" | grep -Eq '^[[:space:]]*direct_media[[:space:]]*:[[:space:]]*(no|false)[[:space:]]*$'; then
  echo "новый шаблон: совпал (ok)"
else
  echo "новый шаблон: НЕ совпал"
fi

if echo "$ep" | grep -Eq "Direct Media *: *no"; then
  echo "старый шаблон: совпал"
else
  echo "старый шаблон: НЕ совпадал никогда -> warn был ложным"
fi

echo "--- строка как её видит grep ---"
echo "$ep" | grep -E 'direct_media' | head -3 | cat -A | head -3
