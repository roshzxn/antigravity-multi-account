# agm and agy bash completion
_agm_get_profiles() {
    if [ -d "$HOME/.config/agy-accounts/profiles" ]; then
        command ls -1 "$HOME/.config/agy-accounts/profiles" 2>/dev/null
    else
        agm list --names 2>/dev/null || true
    fi
}

_agm_completions() {
    local cur prev subcommands
    cur="${COMP_WORDS[COMP_CWORD]}"
    prev="${COMP_WORDS[COMP_CWORD-1]}"

    subcommands="list ls add auth login run switch use select copy cp whoami doctor remove rm env pool sync rename clean prompt completion link unlink links config usage quota export import"

    if [ "$COMP_CWORD" -eq 1 ]; then
        COMPREPLY=( $(compgen -W "$subcommands" -- "$cur") )
        return 0
    fi

    case "$prev" in
        switch|use|select|run|auth|login|remove|rm|env|rename|clean|config)
            local profiles
            profiles="$(_agm_get_profiles)"
            COMPREPLY=( $(compgen -W "$profiles" -- "$cur") )
            return 0
            ;;
        usage|quota)
            local profiles
            profiles="$(_agm_get_profiles)"
            COMPREPLY=( $(compgen -W "$profiles --json --local --no-quota --cached --verbose --sort" -- "$cur") )
            return 0
            ;;
        link)
            if [ "$COMP_CWORD" -eq 2 ]; then
                COMPREPLY=( $(compgen -d -- "$cur") )
            elif [ "$COMP_CWORD" -eq 3 ]; then
                local profiles
                profiles="$(_agm_get_profiles)"
                COMPREPLY=( $(compgen -W "$profiles" -- "$cur") )
            fi
            return 0
            ;;
        unlink)
            COMPREPLY=( $(compgen -d -- "$cur") )
            return 0
            ;;
        copy|cp)
            local profiles
            profiles="$(_agm_get_profiles)"
            COMPREPLY=( $(compgen -W "$profiles" -- "$cur") )
            return 0
            ;;
        sync)
            local profiles
            profiles="$(_agm_get_profiles)"
            COMPREPLY=( $(compgen -W "$profiles --all --dry-run" -- "$cur") )
            return 0
            ;;
        completion)
            COMPREPLY=( $(compgen -W "bash zsh fish --install" -- "$cur") )
            return 0
            ;;
    esac
}
complete -F _agm_completions agm 2>/dev/null || true
complete -F _agm_completions agy-multi 2>/dev/null || true

_agy_completions() {
    local cur prev
    cur="${COMP_WORDS[COMP_CWORD]}"
    prev="${COMP_WORDS[COMP_CWORD-1]}"

    if [[ "$cur" == @* ]]; then
        local prefix="${cur#@}"
        local profiles
        profiles="$(_agm_get_profiles)"
        local matches=()
        for p in $profiles; do
            if [[ "$p" == "$prefix"* ]]; then
                matches+=( "@$p" )
            fi
        done
        COMPREPLY=( "${matches[@]}" )
        return 0
    elif [[ "$prev" == "--profile" || "$prev" == "-P" ]]; then
        local profiles
        profiles="$(_agm_get_profiles)"
        COMPREPLY=( $(compgen -W "$profiles" -- "$cur") )
        return 0
    fi
}
complete -F _agy_completions agy 2>/dev/null || true
