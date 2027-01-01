# ID3 Manager — App Flows

```mermaid
flowchart TD
    CLI["main.py\nCLI / argparse"] --> SyncOnly{--sync-only?}
    SyncOnly -->|yes| SyncExit["OneDriveSync.sync_folder(path)\nthen exit"]
    SyncOnly -->|no| Config["load_config() + validate_config()"]
    Config --> Init["main.py builds the collaborators:\nID3Handler · FolderManager\nACRCloudClient · DiscogsClient (None = lookup off)\nOneDriveSync (if --mirror-onedrive)\nthen passes them to ID3Processor"]
    Init --> Process["processor.process(path)"]

    Process --> PathType{Path type?}
    PathType -->|file| SingleFile["_process_single_file(file)"]
    PathType -->|dir, recursive| Recursive["_process_recursive()\nrglob audio files → unique parent folders\nfilter by --start-at"]
    PathType -->|dir| ProcessFolder

    Recursive --> ProcessFolder["_process_folder(folder_path)"]
    SingleFile --> SingleCue["FLAC + .cue image: offer_split()\nsplit tracks, or virtual tracks if declined"]
    SingleCue --> ProcessFiles

    ProcessFolder --> CueOffer{"offer_split()\nFLAC + .cue image in the folder\nor its disc subfolders: split it?"}
    CueOffer -->|accepted| CueSplit["split_and_stash()\none FLAC per track\noriginals → .cue_image/"]
    CueOffer -->|"no image, declined, or not offered\n(--yes, --dry-run, --rename-only, --edit-only)"| DiscoverFiles
    CueSplit --> DiscoverFiles["discover_audio_files()\nread current tags via ID3Handler"]
    DiscoverFiles --> ExpandCue["expand_cue_images()\nunsplit image → one virtual track per cue track"]
    ExpandCue --> HasAudio{Audio files\nin folder?}
    HasAudio -->|yes| RenameOnly{--rename-only?}
    HasAudio -->|no| OnlyDiscs{"Disc subfolders, and not\n--rename-only / --edit-only?"}
    OnlyDiscs -->|yes| NormalizeDiscs
    OnlyDiscs -->|no| Done

    RenameOnly -->|yes| RenameFlow["_handle_file_renames()\n_handle_folder_rename()"]
    RenameOnly -->|no| DetectDisc["detect_multi_disc_structure()"]

    DetectDisc --> MultiDisc{Multiple disc\nfolders found?}
    MultiDisc -->|yes| NormalizeDiscs["normalize_disc_folder_name()\nfor each disc folder"]
    NormalizeDiscs --> ProcessEachDisc["_process_disc() × N discs\nbackfill disc_number onto files"]
    ProcessEachDisc --> ProcessFiles
    MultiDisc -->|no| NeedWork{Files need\nwork or --force?}
    NeedWork -->|no| FolderRename
    NeedWork -->|yes| ProcessFiles

    ProcessFiles["process_files(audio_files)"] --> PerFile["_process_single_file_obj(af)\nfor each file"]
    PerFile --> ACR{--skip-acr?}
    ACR -->|no| ACRCloud["ACRCloudClient.recognize()\nfingerprint match"]
    ACR -->|yes| DiscogsStep
    ACRCloud --> DiscogsStep{--skip-discogs?}
    DiscogsStep -->|no| DiscogsSearch["DiscogsClient.find_best_release()\nmatch track from release"]
    DiscogsStep -->|yes| ProposeTags
    DiscogsSearch --> ProposeTags["populate proposed_tags\non AudioFile"]
    ProposeTags --> MoreFiles{More files?}
    MoreFiles -->|yes| PerFile
    MoreFiles -->|no| PostProcess

    PostProcess["backfill_disc_info()\ndetect_track_collisions()"] --> Confirm

    Confirm["confirm_tag_changes()\ninteractive loop"] --> Choice{User choice}
    Choice -->|Edit| EditFile["edit_collision_files()"]
    EditFile --> Confirm
    Choice -->|Album Edit| EditAlbum["edit_album()\nacross all files"]
    EditAlbum --> Confirm
    Choice -->|Skip| FolderRename
    Choice -->|Quit| QuitExit["sys.exit(0)\nqueued syncs are not flushed"]
    Choice -->|Apply| ApplyTags

    ApplyTags["apply_tag_changes()"] --> WriteID3["ID3Handler.write_tags()\npreserve existing tags"]
    WriteID3 --> CueApply["apply_cue_changes()\nvirtual tracks only: update .cue + album tags in the FLAC\nrename the pair"]
    CueApply --> FileRenames["_handle_file_renames()\nFolderManager.rename_audio_file()\nqueues the folder for sync"]
    FileRenames --> QueueTags["_push_tag_writes_to_onedrive()\nqueues each tagged file's folder"]
    QueueTags --> FolderRename

    FolderRename["_handle_folder_rename()\ncheck / generate 'YYYY - Album' name"] --> NeedFolderRename{Rename\nneeded?}
    NeedFolderRename -->|no| Flush
    NeedFolderRename -->|yes| CommitLocal["rename_folder() or\nreorganize_multi_disc_album()\nlocal rename, queues the parent folder"]
    CommitLocal --> Flush["_maybe_flush_pending_sync()\nif --mirror-onedrive and folders are queued:\nconfirm, then RemoteSync.sync_folder() for each\n(rclone sync --track-renames)\nfailed folders stay queued"]
    Flush --> Done["Done — next folder"]

    RenameFlow --> Done
    Done -->|after the last folder| Review["_review_skipped_files()"]
    Review --> FinalFlush["_maybe_flush_pending_sync()\nanything still queued"]
    FinalFlush --> Summary["prompts.show_summary(ProcessingStats)"]
```
