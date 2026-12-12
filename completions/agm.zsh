#compdef agm agy agy-multi
_agm() {
    local -a subcommands
    subcommands=(
        'list:List all accounts, emails, and statuses'
        'ls:List all accounts, emails, and statuses'
        'add:Add a new Google account profile'
        'auth:Authenticate or log into a profile'
        'login:Authenticate or log into a profile'
        'run:Run agy within profile environment'
        'switch:Switch active default account (or --best)'
        'use:Switch active default account (or --best)'
        'select:Interactively select active account (or --best)'
        'copy:Copy credentials between profiles'
        'cp:Copy credentials between profiles'
        'whoami:Display current active account'
        'doctor:Run system diagnostics (or --fix)'
        'remove:Delete a profile'
        'rm:Delete a profile'
        'env:Print shell export statements'
        'pool:Execute with quota-aware automatic failover'
        'sync:Synchronize settings and skills across profiles'
        'rename:Rename a profile'
        'clean:Clean cache and stale logs'
        'prompt:Print active profile for shell prompts'
        'completion:Generate or install shell autocompletion script'
        'init-shell:Install or print agy shell wrapper and completions'
        'link:Link a directory to an account profile'
        'unlink:Unlink a directory from its profile'
        'links:List all directory account links'
        'config:Configure or unset profile properties'
        'usage:Display live quota, storage, and conversation usage'
        'quota:Display live quota, storage, and conversation usage'
        'export:Export all profiles and tokens to backup archive'
        'import:Import profiles and tokens from backup archive'
    )

    if (( CURRENT == 2 )); then
        _describe 'command' subcommands
    else
        case "$words[2]" in
            switch|use|select)
                local -a profiles
                profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                profiles+=("--best" "--cached")
                _describe 'profile or option' profiles
                ;;
            run)
                local -a profiles
                profiles=(${(f)"$(agm list --names 2>/dev/null)"} "best")
                _describe 'profile' profiles
                ;;
            auth|login|remove|rm|env|rename|copy|cp|clean)
                local -a profiles
                profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                _describe 'profile' profiles
                ;;
            config)
                if (( CURRENT == 3 )); then
                    local -a profiles
                    profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                    _describe 'profile' profiles
                else
                    _values 'setting' git.name git.email description auto_refresh --unset
                fi
                ;;
            doctor)
                _values 'option' --fix
                ;;
            pool)
                _values 'option' --cached --no-quota-sort
                ;;
            usage|quota)
                local -a profiles
                profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                profiles+=("--json" "--local" "--no-quota" "--cached" "--cache-ttl" "--verbose" "--sort")
                _describe 'profile or option' profiles
                ;;
            link)
                if (( CURRENT == 3 )); then
                    local -a profiles
                    profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                    profiles+=("-d" "--dir")
                    _describe 'profile or option' profiles
                else
                    _files -/
                fi
                ;;
            unlink)
                _files -/
                ;;
            sync)
                local -a profiles
                profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                profiles+=("--all" "--dry-run")
                _describe 'profile or option' profiles
                ;;
            completion)
                _values 'shell' bash zsh fish --install
                ;;
            init-shell)
                _values 'option' bash zsh fish --print
                ;;
        esac
    fi
}

_agy() {
    if [[ "$words[CURRENT]" == @* ]]; then
        local -a profiles at_profiles
        profiles=(${(f)"$(agm list --names 2>/dev/null)"} "best")
        for p in $profiles; do
            at_profiles+=("@$p")
        done
        _describe 'profile' at_profiles
    elif [[ "$words[CURRENT-1]" == "--profile" || "$words[CURRENT-1]" == "-P" ]]; then
        local -a profiles
        profiles=(${(f)"$(agm list --names 2>/dev/null)"} "best")
        _describe 'profile' profiles
    fi
}

compdef _agm agm agy-multi
compdef _agy agy
