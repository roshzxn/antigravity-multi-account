# fish completion for agm and agy
function __agm_profiles
    agm list --names 2>/dev/null
end

complete -c agm -f
complete -c agm -s V -l version -n "__fish_use_subcommand" -d "Show version"
complete -c agm -n "__fish_use_subcommand" -a list -d "List all accounts, emails, and statuses"
complete -c agm -n "__fish_use_subcommand" -a ls -d "List all accounts, emails, and statuses"
complete -c agm -n "__fish_use_subcommand" -a add -d "Add a new Google account profile"
complete -c agm -n "__fish_use_subcommand" -a auth -d "Authenticate or log into a profile"
complete -c agm -n "__fish_use_subcommand" -a login -d "Authenticate or log into a profile"
complete -c agm -n "__fish_use_subcommand" -a run -d "Run agy within profile environment"
complete -c agm -n "__fish_use_subcommand" -a switch -d "Switch active default account"
complete -c agm -n "__fish_use_subcommand" -a use -d "Switch active default account"
complete -c agm -n "__fish_use_subcommand" -a select -d "Interactively select active account"
complete -c agm -n "__fish_use_subcommand" -a copy -d "Copy credentials between profiles"
complete -c agm -n "__fish_use_subcommand" -a cp -d "Copy credentials between profiles"
complete -c agm -n "__fish_use_subcommand" -a whoami -d "Display current active account"
complete -c agm -n "__fish_use_subcommand" -a doctor -d "Run system diagnostics"
complete -c agm -n "__fish_use_subcommand" -a remove -d "Delete a profile"
complete -c agm -n "__fish_use_subcommand" -a rm -d "Delete a profile"
complete -c agm -n "__fish_use_subcommand" -a env -d "Print shell export statements"
complete -c agm -n "__fish_use_subcommand" -a pool -d "Execute with quota-aware automatic failover"
complete -c agm -n "__fish_use_subcommand" -a sync -d "Synchronize settings across profiles"
complete -c agm -n "__fish_use_subcommand" -a rename -d "Rename a profile"
complete -c agm -n "__fish_use_subcommand" -a clean -d "Clean cache and stale logs"
complete -c agm -n "__fish_use_subcommand" -a prompt -d "Print active profile for shell prompt"
complete -c agm -n "__fish_use_subcommand" -a completion -d "Generate or install shell completion script"
complete -c agm -n "__fish_use_subcommand" -a init-shell -d "Install or print agy shell wrapper and completions"
complete -c agm -n "__fish_use_subcommand" -a link -d "Link a directory to an account profile"
complete -c agm -n "__fish_use_subcommand" -a unlink -d "Unlink a directory from its profile"
complete -c agm -n "__fish_use_subcommand" -a links -d "List all directory account links"
complete -c agm -n "__fish_use_subcommand" -a config -d "Configure or unset profile properties"
complete -c agm -n "__fish_use_subcommand" -a usage -d "Display live quota, storage, and conversation usage"
complete -c agm -n "__fish_use_subcommand" -a quota -d "Display live quota, storage, and conversation usage"
complete -c agm -n "__fish_use_subcommand" -a export -d "Export profiles to backup archive"
complete -c agm -n "__fish_use_subcommand" -a import -d "Import profiles from backup archive"

for cmd in switch use select run auth login remove rm env rename copy cp clean config usage quota link
    complete -c agm -n "__fish_seen_subcommand_from $cmd" -a "(__agm_profiles)"
end

complete -c agm -n "__fish_seen_subcommand_from run" -a best -d "Auto-select highest remaining quota profile"
complete -c agm -n "__fish_seen_subcommand_from switch use select" -l best -d "Switch to highest remaining quota profile"
complete -c agm -n "__fish_seen_subcommand_from switch use select pool usage quota" -l cached -d "Use cached quota snapshot"
complete -c agm -n "__fish_seen_subcommand_from doctor" -l fix -d "Auto-repair safe environment issues"
complete -c agm -n "__fish_seen_subcommand_from config" -l unset -d "Remove a profile config property"
complete -c agm -n "__fish_seen_subcommand_from pool" -l no-quota-sort -d "Skip quota ranking"
complete -c agm -n "__fish_seen_subcommand_from completion" -a "bash zsh fish" -l install
complete -c agm -n "__fish_seen_subcommand_from init-shell" -a "bash zsh fish" -l print
