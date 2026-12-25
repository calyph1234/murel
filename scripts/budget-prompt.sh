# AI の月の予算の残りを、ターミナルのプロンプトの頭に出す（見た目だけ。文章は出さず、コマンドも止めない）。
# 使い方：~/.bashrc の最後に  . ~/murel/scripts/budget-prompt.sh
# - bin/murel が動いている間：いつも [AI残り$4.79] を出す
# - 残りが $0.50 未満：staff が動いていなくても、赤で出す
# 残額は AI を呼ぶたびに /var/tmp/murel-budget/status に書く（手元の見積もり）。

MUREL_BUDGET_STATUS=${MUREL_BUDGET_STATUS:-/var/tmp/murel-budget/status}
# bin/murel を動かすユーザー（鍵を専用のユーザーに分けているときは、その名前にする）。
MUREL_STAFF_USER=${MUREL_STAFF_USER:-$(id -un)}
MUREL_BUDGET_ALERT_CENTS=${MUREL_BUDGET_ALERT_CENTS:-50}

_murel_budget_prompt() {
    local month remaining budget text now prefix=""
    if [ -r "$MUREL_BUDGET_STATUS" ] && read -r month remaining budget < "$MUREL_BUDGET_STATUS" 2>/dev/null \
            && [[ "$remaining" =~ ^-?[0-9]+$ && "$budget" =~ ^[0-9]+$ ]]; then
        # 月が変わっていたら、まだ使っていないので予算いっぱいとみなす。
        printf -v now '%(%Y-%m)T' -1
        [ "$month" = "$now" ] || remaining=$budget
        if (( remaining < 0 )); then
            printf -v text '[AI予算超過$%d.%02d]' $(( -remaining / 100 )) $(( -remaining % 100 ))
        else
            printf -v text '[AI残り$%d.%02d]' $(( remaining / 100 )) $(( remaining % 100 ))
        fi
        if (( remaining < MUREL_BUDGET_ALERT_CENTS )); then
            prefix="\[\e[1;97;41m\]${text}\[\e[0m\] "
        elif pgrep -u "$MUREL_STAFF_USER" -f 'bin/murel' >/dev/null 2>&1; then
            prefix="\[\e[36m\]${text}\[\e[0m\] "
        fi
    fi
    PS1="${prefix}${_MUREL_BASE_PS1}"
}

if [ -z "${_MUREL_BASE_PS1+x}" ]; then
    _MUREL_BASE_PS1=$PS1
    PROMPT_COMMAND="_murel_budget_prompt${PROMPT_COMMAND:+; $PROMPT_COMMAND}"
fi
