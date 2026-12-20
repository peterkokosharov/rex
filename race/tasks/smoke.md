---
test = 'test "$(cat hello.txt)" = "hello world"'
timeout_min = 2
---
# Task: hello file

Create a file `hello.txt` in the current folder whose only content is the line `hello world`.
