# fish completion for agm and agy
function __agm_profiles
    agm list --names 2>/dev/null
end

complete -c agm -f
complete -c agm -n "__fish_use_subcommand" -a list -d "List all accounts, emails, and statuses"
complete -c agm -n "__fish_use_subcommand" -a add -d "Add a new Google account profile"
complete -c agm -n "__fish_use_subcommand" -a auth -d "Authenticate or log into a profile"
complete -c agm -n "__fish_use_subcommand" -a run -d "Run agy within profile environment"
complete -c agm -n "__fish_use_subcommand" -a switch -d "Switch active default account"
complete -c agm -n "__fish_use_subcommand" -a select -d "Interactively select active account"
complete -c agm -n "__fish_use_subcommand" -a copy -d "Copy credentials between profiles"
complete -c agm -n "__fish_use_subcommand" -a whoami -d "Display current active account"
complete -c agm -n "__fish_use_subcommand" -a doctor -d "Run system diagnostics"
complete -c agm -n "__fish_use_subcommand" -a remove -d "Delete a profile"
complete -c agm -n "__fish_use_subcommand" -a env -d "Print shell export statements"
complete -c agm -n "__fish_use_subcommand" -a pool -d "Execute with automatic failover"
complete -c agm -n "__fish_use_subcommand" -a sync -d "Synchronize settings across profiles"
complete -c agm -n "__fish_use_subcommand" -a rename -d "Rename a profile"
complete -c agm -n "__fish_use_subcommand" -a clean -d "Clean cache and stale logs"
complete -c agm -n "__fish_use_subcommand" -a prompt -d "Print active profile for shell prompt"
complete -c agm -n "__fish_use_subcommand" -a completion -d "Generate shell completion script"
complete -c agm -n "__fish_use_subcommand" -a link -d "Link a directory to an account profile"
complete -c agm -n "__fish_use_subcommand" -a unlink -d "Unlink a directory from its profile"
complete -c agm -n "__fish_use_subcommand" -a links -d "List all directory account links"
complete -c agm -n "__fish_use_subcommand" -a config -d "Configure profile properties"
complete -c agm -n "__fish_use_subcommand" -a usage -d "Display live quota, storage, and conversation usage"
complete -c agm -n "__fish_use_subcommand" -a quota -d "Display live quota, storage, and conversation usage"
complete -c agm -n "__fish_use_subcommand" -a export -d "Export profiles to backup archive"
complete -c agm -n "__fish_use_subcommand" -a import -d "Import profiles from backup archive"

for cmd in switch select run auth login remove rm env rename copy cp clean config usage quota
    complete -c agm -n "__fish_seen_subcommand_from $cmd" -a "(__agm_profiles)"
end
