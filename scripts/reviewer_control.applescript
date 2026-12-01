-- Source for the candidate control app. No Terminal, broad kill, or download command.
-- The builder substitutes the checkout path; do not edit the installed legacy apps.
property projectPath : "__PROJECT_PATH__"
property isolatedMode : __ISOLATED_MODE__
on controlCommand(args)
    if isolatedMode then set args to args & " --isolated"
    return do shell script quoted form of (projectPath & "/scripts/reviewer_control.sh") & " " & args
end controlCommand
on run
    activate
    set selectedModel to ""
    set devOption to ""
    repeat
        try
            set stateText to controlCommand("status --plain")
            set choices to {"Select local model", "Start reviewer", "Open reviewer", "Restart application", "Stop application", "Unload owned model", "Refresh status", "Add model folder", "Advanced connection and instance", "Quit control window"}
            set windowTitle to "Academic Manuscript Reviewer"
            set contextText to "Selected model: " & selectedModel
            if isolatedMode then
                set choices to {"Start reviewer", "Open reviewer", "Stop application", "Refresh status", "Quit control window"}
                set windowTitle to "Reviewer Control — Isolated 8093"
                set contextText to "Isolated test store and ownership records. Existing external model only; model changes disabled."
            end if
            set instanceLabel to "normal"
            if devOption is not "" then set instanceLabel to "dev"
            if isolatedMode then set instanceLabel to "isolated"
            set defaultAction to "Start reviewer"
            if stateText contains (instanceLabel & ": running") then set defaultAction to "Open reviewer"
            set instructionsText to "Choose an action below, then click OK. Refresh status updates the status above and returns to this menu."
            set picked to choose from list choices with title windowTitle with prompt stateText & return & return & contextText & return & return & instructionsText default items {defaultAction}
            if picked is false then return
            set action to item 1 of picked
            if action is "Quit control window" then return
            if action is "Select local model" then
                set rows to paragraphs of controlCommand("models --plain")
                set selectedRow to choose from list rows with title "Local appraisal models" with prompt "Files complete; load compatibility remains unconfirmed. No model will be downloaded."
                if selectedRow is not false then
                    set oldDelimiters to AppleScript's text item delimiters
                    set AppleScript's text item delimiters to tab
                    set selectedModel to last text item of (item 1 of selectedRow)
                    set AppleScript's text item delimiters to oldDelimiters
                end if
            else if action is "Add model folder" then
                set folderPath to POSIX path of (choose folder with prompt "Choose an existing local model folder")
                controlCommand("add-directory --path " & quoted form of folderPath)
            else if action is "Advanced connection and instance" then
                set advancedChoice to choose from list {"Normal application", "Development application", "External model connection"} with title "Advanced settings"
                if advancedChoice is not false then
                    if item 1 of advancedChoice is "Development application" then
                        set devOption to " --dev"
                    else if item 1 of advancedChoice is "Normal application" then
                        set devOption to ""
                    else
                        set connectionURL to text returned of (display dialog "Existing loopback model server address" default answer "http://127.0.0.1:8081")
                        controlCommand("connect --url " & quoted form of connectionURL)
                        set selectedModel to ""
                    end if
                end if
            else if action is "Start reviewer" then
                set modelOption to ""
                if selectedModel is not "" then set modelOption to " --model " & quoted form of selectedModel
                with timeout of 900 seconds
                    controlCommand("start" & devOption & modelOption)
                end timeout
                controlCommand("open" & devOption)
            else if action is "Open reviewer" then
                controlCommand("open" & devOption)
            else if action is "Restart application" then
                -- Restart does not switch/unload the model.
                with timeout of 180 seconds
                    controlCommand("restart" & devOption)
                end timeout
            else if action is "Stop application" then
                controlCommand("stop" & devOption)
            else if action is "Unload owned model" then
                controlCommand("unload")
            end if
        on error messageText number errorNumber
            if errorNumber is not -128 then display dialog messageText with title "Reviewer control" buttons {"OK"} default button "OK"
        end try
    end repeat
end run
