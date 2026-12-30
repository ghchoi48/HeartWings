; python scripts/build_desktop.py supplies these values from program_info.py.
#if Ver < EncodeVer(6, 3, 0)
  #error Inno Setup 6.3 or newer is required.
#endif
#ifndef AppName
  #error Run python scripts/build_desktop.py to supply AppName and AppVersion.
#endif
#ifndef AppVersion
  #error AppVersion is required.
#endif
#ifndef SourceRoot
  #define SourceRoot SourcePath + ".."
#endif
#ifndef BundleDir
  #define BundleDir SourceRoot + "\dist\maeumnarae"
#endif

[Setup]
AppId={{B07A15E7-A888-4BA8-B46B-507925BAB2D6}
AppName={#AppName} (OAuth Review)
AppVersion={#AppVersion}
AppPublisher=최규호
AppPublisherURL=https://github.com/ghchoi48/HeartWings
DefaultDirName={localappdata}\Programs\HeartWings-Review
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
OutputDir={#SourceRoot}\dist\installer
OutputBaseFilename=maeumnarae-{#AppVersion}-windows-x64-setup
SetupIconFile={#SourceRoot}\resources\icons\icon.ico
UninstallDisplayName={#AppName} (OAuth Review)
UninstallDisplayIcon={app}\maeumnarae.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
DisableProgramGroupPage=yes
UsePreviousTasks=no

[Languages]
#if Ver >= EncodeVer(6, 5, 0)
Name: "korean"; MessagesFile: "languages\Korean.isl"
#else
Name: "korean"; MessagesFile: "languages\Korean-6.3.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "바탕 화면 바로가기 만들기"; GroupDescription: "바로가기:"

[InstallDelete]
; Remove the previous PyInstaller bundle before copying the new version.
; This also cleans up libraries no longer included in the new bundle.
; Keep deletion scoped to program files; never delete {app} or user data.
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\maeumnarae.exe"

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\{#AppName} (OAuth Review)"; Filename: "{app}\maeumnarae.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\{#AppName} (OAuth Review)"; Filename: "{app}\maeumnarae.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\maeumnarae.exe"; Description: "{#AppName} (OAuth Review) 실행"; Flags: nowait postinstall skipifsilent

[Code]
const
  WebViewKey = 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  BootstrapperURL = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703';
var
  DeleteUserData, IsUpdate: Boolean;

procedure CurPageChanged(CurPageID: Integer);
begin
  { Inno restores the previous installation directory for this AppId. }
  if (CurPageID = wpReady) or (CurPageID = wpInstalling) then
    IsUpdate := FileExists(AddBackslash(WizardDirValue) + 'maeumnarae.exe');
  if not IsUpdate then exit;
  case CurPageID of
    wpReady: begin
      WizardForm.PageNameLabel.Caption := '업데이트 준비 완료';
      WizardForm.PageDescriptionLabel.Caption := '기존 {#AppName} (OAuth Review)를 {#AppVersion} 버전으로 업데이트합니다.';
      WizardForm.ReadyLabel.Caption := '상담 데이터와 설정은 유지됩니다. 계속하려면 업데이트를 누르세요.';
      WizardForm.NextButton.Caption := '업데이트(&U)';
    end;
    wpInstalling: begin
      WizardForm.PageNameLabel.Caption := '{#AppName} (OAuth Review) 업데이트 중';
      WizardForm.PageDescriptionLabel.Caption := '{#AppVersion} 버전으로 업데이트하고 있습니다. 잠시 기다려 주세요.';
    end;
    wpFinished: begin
      WizardForm.FinishedHeadingLabel.Caption := '{#AppName} (OAuth Review) 업데이트 완료';
      if not WizardForm.YesRadio.Visible then
        WizardForm.FinishedLabel.Caption := '{#AppName} (OAuth Review) {#AppVersion} 버전으로 업데이트했습니다.';
    end;
  end;
end;

function HasRuntimeAt(RootKey: Integer): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(RootKey, WebViewKey, 'pv', Version);
  if Result then
    Result := (Version <> '') and (Version <> '0.0.0.0');
end;

function HasWebView2: Boolean;
begin
  Result := HasRuntimeAt(HKLM32) or HasRuntimeAt(HKCU64) or HasRuntimeAt(HKCU32);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
begin
  Result := '';
  if HasWebView2 then exit;
  try
    WizardForm.StatusLabel.Caption := 'Microsoft WebView2 다운로드 및 설치 중...';
    DownloadTemporaryFile(BootstrapperURL, 'MicrosoftEdgeWebview2Setup.exe', '', nil);
    if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'),
        '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ExitCode) then
      Result := 'WebView2 설치 프로그램 실행 실패: ' + SysErrorMessage(ExitCode)
    else if (ExitCode <> 0) and (ExitCode <> 3010) then
      Result := 'WebView2 설치 실패. 오류 코드: ' + IntToStr(ExitCode)
    else if not HasWebView2 then
      Result := 'WebView2 설치를 확인할 수 없습니다. 인터넷 연결과 시스템 정책을 확인하세요.'
    else if ExitCode = 3010 then begin
      NeedsRestart := True;
      Result := 'WebView2 설치를 마치려면 Windows를 다시 시작한 후 설치 프로그램을 실행하세요.';
    end;
  except
    Result := 'WebView2 다운로드 또는 설치 실패: ' + GetExceptionMessage;
  end;
end;

function UserDataDir: String;
begin
  Result := ExpandConstant('{localappdata}\HeartWings-Review');
end;

function InitializeUninstall: Boolean;
var
  Form: TSetupForm;
  Check: TNewCheckBox;
  Info: TNewStaticText;
  ContinueButton, CancelButton: TNewButton;
begin
  Result := True;
  DeleteUserData := False;
  if UninstallSilent then exit;
#if Ver >= EncodeVer(6, 6, 0)
  Form := CreateCustomForm(ScaleX(620), ScaleY(290), False, False);
#else
  Form := CreateCustomForm;
#endif
  try
    Form.Caption := '{#AppName} (OAuth Review) 제거';
#if Ver < EncodeVer(6, 6, 0)
    Form.ClientWidth := ScaleX(620);
    Form.ClientHeight := ScaleY(290);
#endif
    Info := TNewStaticText.Create(Form);
    Info.Parent := Form;
    Info.SetBounds(ScaleX(16), ScaleY(16), ScaleX(588), ScaleY(180));
    Info.AutoSize := False;
    Info.WordWrap := True;
    Info.Caption := '{#AppName} (OAuth Review)를 종료한 후 계속하세요. 기본적으로 프로그램과 바로가기만 제거하고 사용자 데이터는 보관합니다.' + #13#10#13#10 +
      '전체 삭제를 선택하면 아래 폴더의 모든 파일(상담 DB, 보안 키, 내부 백업, 설정, 음성 모델, 개발용 DB 포함)과 앱 로그 및 임시 업데이트 파일을 영구 삭제합니다.' + #13#10 +
      UserDataDir + #13#10#13#10 +
      '다른 위치에 따로 저장한 DB와 백업은 유지됩니다.';
    Check := TNewCheckBox.Create(Form);
    Check.Parent := Form;
    Check.SetBounds(ScaleX(16), ScaleY(202), ScaleX(588), ScaleY(24));
    Check.Caption := '상담 DB와 내부 백업을 포함한 모든 {#AppName} (OAuth Review) 데이터 삭제';
    Check.Checked := False;
    ContinueButton := TNewButton.Create(Form);
    ContinueButton.Parent := Form;
    ContinueButton.SetBounds(ScaleX(408), ScaleY(246), ScaleX(90), ScaleY(28));
    ContinueButton.Caption := '계속';
    ContinueButton.ModalResult := mrOK;
    ContinueButton.Default := True;
    CancelButton := TNewButton.Create(Form);
    CancelButton.Parent := Form;
    CancelButton.SetBounds(ScaleX(508), ScaleY(246), ScaleX(90), ScaleY(28));
    CancelButton.Caption := '취소';
    CancelButton.ModalResult := mrCancel;
    CancelButton.Cancel := True;
    Result := Form.ShowModal = mrOK;
    if Result and Check.Checked then begin
      Result := MsgBox('상담 DB와 보안 키, 내부 백업을 포함해 아래 폴더 전체와 앱 로그 및 임시 업데이트 파일을 삭제하시겠습니까?' + #13#10#13#10 +
        UserDataDir + #13#10#13#10 + '삭제한 데이터는 복구할 수 없습니다.',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
      DeleteUserData := Result;
    end;
  finally
    Form.Free;
  end;
end;

function FileAttributes(Path: String): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall uninstallonly';

function IsReparsePoint(Path: String): Boolean;
begin
  Result := DirExists(Path) and ((FileAttributes(Path) and $400) <> 0);
end;

function RemoveUserData: Boolean;
var
  DB: String;
begin
  Result := False;
  if IsReparsePoint(UserDataDir) or IsReparsePoint(UserDataDir + '\data') then exit;
  { Preserve keys and recovery files if the main DB is locked. }
  DB := UserDataDir + '\data\maeumnarae.db';
  if FileExists(DB) and not DeleteFile(DB) then exit;
  Result := not DirExists(UserDataDir) or DelTree(UserDataDir, True, True, True);
end;

procedure RemoveTempFolder(Path: String; var Failures: String);
begin
  if DirExists(Path) and not DelTree(Path, True, True, True) then
    Failures := Failures + Path + #13#10;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Logs, TempRoot, Failures: String;
begin
  if (CurUninstallStep <> usPostUninstall) or not DeleteUserData or UninstallSilent then exit;
  Failures := '';
  if not RemoveUserData then Failures := UserDataDir + #13#10;

  { A custom installation directory may contain unrelated files. }
  Logs := ExpandConstant('{app}\logs');
  if DirExists(Logs) then begin
    if IsReparsePoint(Logs) or
       not DelTree(Logs + '\startup-*.log', False, True, False) or
       not DelTree(Logs + '\maeumnarae.log*', False, True, False) then
      Failures := Failures + Logs + #13#10;
    RemoveDir(Logs);
    RemoveDir(ExpandConstant('{app}'));
  end;

  { Match Python tempfile's environment variable order. }
  TempRoot := GetEnv('TMPDIR');
  if TempRoot = '' then TempRoot := GetEnv('TEMP');
  if TempRoot = '' then TempRoot := GetEnv('TMP');
  if TempRoot <> '' then begin
    TempRoot := AddBackslash(TempRoot) + 'HeartWings-Review';
    if IsReparsePoint(TempRoot) then
      Failures := Failures + TempRoot + #13#10
    else begin
      RemoveTempFolder(TempRoot + '\updates', Failures);
      RemoveTempFolder(TempRoot + '\logs', Failures);
      RemoveDir(TempRoot);
    end;
  end;
  if Failures <> '' then
    MsgBox('일부 데이터를 삭제하지 못했습니다. 앱을 종료하고 다음 폴더를 확인하세요.' + #13#10 +
      Failures, mbError, MB_OK);
end;
