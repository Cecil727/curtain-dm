; Tauri already removes the bundle-ID directories when the user opts in.
; Curtain's backend data and logs live under a separate, fixed directory.
!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $DeleteAppDataCheckboxState = ${BST_CHECKED}
  ${AndIf} $UpdateMode <> 1
    SetShellVarContext current
    ${If} $LOCALAPPDATA != ""
      Push "$LOCALAPPDATA\Curtain"
      Call un.CurtainRemoveDataTree
      IfFileExists "$LOCALAPPDATA\Curtain" 0 +2
      MessageBox MB_OK|MB_ICONEXCLAMATION "部分帷幕应用数据无法删除：$\r$\n$LOCALAPPDATA\Curtain" /SD IDOK
    ${EndIf}
  ${EndIf}
!macroend

; NSIS RMDir /r follows directory junctions. Walk only ordinary directories,
; and remove junctions and other directory links without visiting their targets.
Function un.CurtainRemoveDataTree
  Exch $0
  Push $1
  Push $2

  System::Call 'kernel32::GetFileAttributesW(w r0) i .r1'
  ${If} $1 != -1
    IntOp $2 $1 & 0x10 ; FILE_ATTRIBUTE_DIRECTORY
    ${If} $2 != 0
      IntOp $2 $1 & 0x400 ; FILE_ATTRIBUTE_REPARSE_POINT
      ${If} $2 == 0
        ClearErrors
        FindFirst $1 $2 "$0\*"
        ${IfNot} ${Errors}
          ${Do}
            ${If} $2 != "."
            ${AndIf} $2 != ".."
              Push "$0\$2"
              Call un.CurtainRemoveDataTree
            ${EndIf}
            ClearErrors
            FindNext $1 $2
          ${LoopUntil} ${Errors}
          FindClose $1
        ${EndIf}
      ${EndIf}
      RMDir "$0"
    ${Else}
      Delete "$0"
    ${EndIf}
  ${EndIf}

  Pop $2
  Pop $1
  Pop $0
FunctionEnd
