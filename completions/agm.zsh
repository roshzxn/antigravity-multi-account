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
        'switch:Switch active default account'
        'use:Switch active default account'
        'select:Interactively select active account'
        'copy:Copy credentials between profiles'
        'cp:Copy credentials between profiles'
        'whoami:Display current active account'
        'doctor:Run system diagnostics'
        'remove:Delete a profile'
        'rm:Delete a profile'
        'env:Print shell export statements'
        'pool:Execute with automatic failover'
        'sync:Synchronize settings and skills across profiles'
        'rename:Rename a profile'
        'clean:Clean cache and stale logs'
        'prompt:Print active profile for shell prompts'
        'completion:Generate shell autocompletion script'
        'link:Link a directory to an account profile'
        'unlink:Unlink a directory from its profile'
        'links:List all directory account links'
        'config:Configure profile properties'
        'usage:Display live quota, storage, and conversation usage'
        'quota:Display live quota, storage, and conversation usage'
        'export:Export all profiles and tokens to backup archive'
        'import:Import profiles and tokens from backup archive'
    )

    if (( CURRENT == 2 )); then
        _describe 'command' subcommands
    else
        case "$words[2]" in
            switch|use|select|run|auth|login|remove|rm|env|rename|copy|cp|clean|config)
                local -a profiles
                profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                _describe 'profile' profiles
                ;;
            usage|quota)
                local -a profiles
                profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                profiles+=("--json" "--local" "--no-quota" "--cached" "--verbose" "--sort")
                _describe 'profile or option' profiles
                ;;
            link)
                if (( CURRENT == 3 )); then
                    _files -/
                elif (( CURRENT == 4 )); then
                    local -a profiles
                    profiles=(${(f)"$(agm list --names 2>/dev/null)"})
                    _describe 'profile' profiles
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
                _values 'shell' bash zsh fish
                ;;
        esac
    fi
}

_agy() {
    if [[ "$words[CURRENT]" == @* ]]; then
        local -a profiles at_profiles
        profiles=(${(f)"$(agm list --names 2>/dev/null)"})
        for p in $profiles; do
            at_profiles+=("@$p")
        done
        _describe 'profile' at_profiles
    fi
}

compdef _agm agm agy-multi
compdef _agy agy
