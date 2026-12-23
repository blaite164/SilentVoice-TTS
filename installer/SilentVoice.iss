; SilentVoice.iss — Інсталятор та деінсталятор (Inno Setup 6) для SilentVoice TTS
#define AppName "SilentVoice TTS"
#define AppVersion "1.3.1"
#define AppPublisher "SilentVoice"
#define AppExeName "SilentVoice.exe"
#define AppMutexName "SilentVoiceTTS_Mutex"

[Setup]
AppId={{9F2B7C4E-8A1D-4E53-B694-1C7D2F5A8E03}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={commonpf}\SilentVoice
DefaultGroupName={#AppName}
AllowNoIcons=no
DirExistsWarning=no
DisableProgramGroupPage=no
OutputDir=..\dist\installer
OutputBaseFilename=SilentVoice_Setup_{#AppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
#ifdef FastBuild
Compression=lzma2/fast
SolidCompression=no
#else
Compression=lzma2/ultra64
SolidCompression=yes
#endif
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=6
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
UsedUserAreasWarning=no
WizardStyle=modern
DisableWelcomePage=no
ShowLanguageDialog=yes
LanguageDetectionMethod=uilanguage
AppMutex={#AppMutexName}
CloseApplications=yes
RestartApplications=no
#if Pos(".", AppVersion) == 0
VersionInfoVersion={#AppVersion}.0
#else
VersionInfoVersion={#AppVersion}
#endif
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Installer
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"
Name: "ar"; MessagesFile: "compiler:Languages\Arabic.isl"
Name: "bg"; MessagesFile: "compiler:Languages\Bulgarian.isl"
Name: "ca"; MessagesFile: "compiler:Languages\Catalan.isl"
Name: "co"; MessagesFile: "compiler:Languages\Corsican.isl"
Name: "cs"; MessagesFile: "compiler:Languages\Czech.isl"
Name: "da"; MessagesFile: "compiler:Languages\Danish.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "fi"; MessagesFile: "compiler:Languages\Finnish.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "he"; MessagesFile: "compiler:Languages\Hebrew.isl"
Name: "hu"; MessagesFile: "compiler:Languages\Hungarian.isl"
Name: "hy"; MessagesFile: "compiler:Languages\Armenian.isl"
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "nl"; MessagesFile: "compiler:Languages\Dutch.isl"
Name: "no"; MessagesFile: "compiler:Languages\Norwegian.isl"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"
Name: "pt_br"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "sk"; MessagesFile: "compiler:Languages\Slovak.isl"
Name: "sl"; MessagesFile: "compiler:Languages\Slovenian.isl"
Name: "sv"; MessagesFile: "compiler:Languages\Swedish.isl"
Name: "ta"; MessagesFile: "compiler:Languages\Tamil.isl"
Name: "th"; MessagesFile: "compiler:Languages\Thai.isl"
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[CustomMessages]
en.DesktopIconDesc=Create a desktop shortcut
en.AutostartDesc=Start {#AppName} automatically with Windows (minimized to tray)
en.LaunchApp=Launch {#AppName}
en.RemoveUserDataPrompt=Do you also want to remove all user settings, quick phrases, Telegram session, and downloaded local TTS models (%APPDATA%\SilentVoice)?

uk.DesktopIconDesc=Створити ярлик на робочому столі
uk.AutostartDesc=Запускати {#AppName} автоматично разом із Windows (згорнутим у трей)
uk.LaunchApp=Запустити {#AppName}
uk.RemoveUserDataPrompt=Видалити також усі налаштування користувача, швидкі фрази, сесію Telegram та завантажені локальні TTS-моделі (%APPDATA%\SilentVoice)?

ar.DesktopIconDesc=إنشاء اختصار على سطح المكتب
ar.AutostartDesc=بدء تشغيل {#AppName} تلقائيًا مع Windows (مصغّرًا في شريط المهام)
ar.LaunchApp=تشغيل {#AppName}
ar.RemoveUserDataPrompt=هل تريد أيضًا إزالة جميع إعدادات المستخدم والعبارات السريعة وجلسة Telegram ونماذج TTS المحلية التي تم تنزيلها (%APPDATA%\SilentVoice)؟

bg.DesktopIconDesc=Създаване на пряк път на работния плот
bg.AutostartDesc=Автоматично стартиране на {#AppName} с Windows (минимизиран в системния трей)
bg.LaunchApp=Стартиране на {#AppName}
bg.RemoveUserDataPrompt=Искате ли да премахнете също всички потребителски настройки, бързи фрази, сесията в Telegram и изтеглените локални TTS модели (%APPDATA%\SilentVoice)?

ca.DesktopIconDesc=Crea una drecera a l'escriptori
ca.AutostartDesc=Inicia {#AppName} automàticament amb Windows (minimitzat a la safata)
ca.LaunchApp=Inicia {#AppName}
ca.RemoveUserDataPrompt=Voleu eliminar també tota la configuració d'usuari, les frases ràpides, la sessió de Telegram i els models TTS locals baixats (%APPDATA%\SilentVoice)?

co.DesktopIconDesc=Creà un accurciatoghju nant'à u screnu
co.AutostartDesc=Lancià {#AppName} autumaticamente cù Windows (riduttu in a barra)
co.LaunchApp=Lancià {#AppName}
co.RemoveUserDataPrompt=Vulete caccià dinù tutte e preferenze di l'utilizatore, e frasi rapide, a sessione Telegram è i mudelli TTS lucali scaricati (%APPDATA%\SilentVoice)?

cs.DesktopIconDesc=Vytvořit zástupce na ploše
cs.AutostartDesc=Spouštět {#AppName} automaticky při startu Windows (minimalizovaně v oznamovací oblasti)
cs.LaunchApp=Spustit {#AppName}
cs.RemoveUserDataPrompt=Chcete také odstranit všechna uživatelská nastavení, rychlé fráze, relaci Telegram a stažené místní modely TTS (%APPDATA%\SilentVoice)?

da.DesktopIconDesc=Opret en genvej på skrivebordet
da.AutostartDesc=Start {#AppName} automatisk med Windows (minimeret i proceslinjen)
da.LaunchApp=Start {#AppName}
da.RemoveUserDataPrompt=Vil du også fjerne alle brugerindstillinger, hurtige sætninger, Telegram-session og downloadede lokale TTS-modeller (%APPDATA%\SilentVoice)?

de.DesktopIconDesc=Desktop-Verknüpfung erstellen
de.AutostartDesc={#AppName} automatisch mit Windows starten (im Infobereich minimiert)
de.LaunchApp={#AppName} starten
de.RemoveUserDataPrompt=Möchten Sie auch alle Benutzereinstellungen, Schnellphrasen, die Telegram-Sitzung und heruntergeladene lokale TTS-Modelle (%APPDATA%\SilentVoice) entfernen?

es.DesktopIconDesc=Crear un acceso directo en el escritorio
es.AutostartDesc=Iniciar {#AppName} automáticamente con Windows (minimizado en la bandeja)
es.LaunchApp=Iniciar {#AppName}
es.RemoveUserDataPrompt=¿Desea eliminar también toda la configuración del usuario, frases rápidas, sesión de Telegram y los modelos TTS locales descargados (%APPDATA%\SilentVoice)?

fi.DesktopIconDesc=Luo pikakuvake työpöydälle
fi.AutostartDesc=Käynnistä {#AppName} automaattisesti Windowsin mukana (pienennettynä ilmaisinalueelle)
fi.LaunchApp=Käynnistä {#AppName}
fi.RemoveUserDataPrompt=Haluatko poistaa myös kaikki käyttäjäasetukset, pikalauseet, Telegram-istunnon ja ladatut paikalliset TTS-mallit (%APPDATA%\SilentVoice)?

fr.DesktopIconDesc=Créer un raccourci sur le Bureau
fr.AutostartDesc=Lancer {#AppName} automatiquement au démarrage de Windows (réduit dans la barre d'état)
fr.LaunchApp=Lancer {#AppName}
fr.RemoveUserDataPrompt=Voulez-vous également supprimer tous les paramètres utilisateur, phrases rapides, session Telegram et modèles TTS locaux téléchargés (%APPDATA%\SilentVoice) ?

he.DesktopIconDesc=צור קיצור דרך בשולחן העבודה
he.AutostartDesc=הפעל את {#AppName} אוטומטית עם Windows (ממוזער למגש המערכת)
he.LaunchApp=הפעל את {#AppName}
he.RemoveUserDataPrompt=האם ברצונך להסיר גם את כל הגדרות המשתמש, הביטויים המהירים, הפעלת Telegram ומודלי ה-TTS המקומיים שהורדו (%APPDATA%\SilentVoice)?

hu.DesktopIconDesc=Asztali parancsikon létrehozása
hu.AutostartDesc=A {#AppName} automatikus indítása a Windows rendszerrel (tálcára kicsinyítve)
hu.LaunchApp=A {#AppName} indítása
hu.RemoveUserDataPrompt=Eltávolítja az összes felhasználói beállítást, gyors kifejezést, Telegram-munkamenetet és letöltött helyi TTS-modellt is (%APPDATA%\SilentVoice)?

hy.DesktopIconDesc=Ստեղծել դյուրանցում աշխատասեղանին
hy.AutostartDesc=Գործարկել {#AppName}-ը ավտոմատ կերպով Windows-ի հետ (ծալված համակարգային սկուտեղում)
hy.LaunchApp=Գործարկել {#AppName}-ը
hy.RemoveUserDataPrompt=Ցանկանո՞ւմ եք հեռացնել նաև օգտատիրոջ բոլոր կարգավորումները, արագ արտահայտությունները, Telegram-ի սեսիան և ներբեռնված տեղական TTS մոդելները (%APPDATA%\SilentVoice)։

it.DesktopIconDesc=Crea un collegamento sul desktop
it.AutostartDesc=Avvia automaticamente {#AppName} con Windows (ridotto a icona)
it.LaunchApp=Avvia {#AppName}
it.RemoveUserDataPrompt=Vuoi rimuovere anche tutte le impostazioni utente, le frasi rapide, la sessione Telegram e i modelli TTS locali scaricati (%APPDATA%\SilentVoice)?

ja.DesktopIconDesc=デスクトップにショートカットを作成する
ja.AutostartDesc=Windows の起動時に {#AppName} を自動的に開始する（トレイに最小化）
ja.LaunchApp={#AppName} を起動
ja.RemoveUserDataPrompt=すべてのユーザー設定、クイックフレーズ、Telegram セッション、およびダウンロードされたローカル TTS モデル（%APPDATA%\SilentVoice）も削除しますか？

ko.DesktopIconDesc=바탕 화면에 바로 가기 만들기
ko.AutostartDesc=Windows 시작 시 {#AppName} 자동 실행(트레이로 최소화)
ko.LaunchApp={#AppName} 실행
ko.RemoveUserDataPrompt=모든 사용자 설정, 빠른 문구, Telegram 세션 및 다운로드한 로컬 TTS 모델(%APPDATA%\SilentVoice)도 삭제하시겠습니까?

nl.DesktopIconDesc=Snelkoppeling op het bureaublad maken
nl.AutostartDesc={#AppName} automatisch starten met Windows (geminimaliseerd in systeemvak)
nl.LaunchApp={#AppName} starten
nl.RemoveUserDataPrompt=Wilt u ook alle gebruikersinstellingen, snelle zinnen, de Telegram-sessie en gedownloade lokale TTS-modellen (%APPDATA%\SilentVoice) verwijderen?

no.DesktopIconDesc=Opprett en snarvei på skrivebordet
no.AutostartDesc=Start {#AppName} automatisk med Windows (minimert i systemstatusfeltet)
no.LaunchApp=Start {#AppName}
no.RemoveUserDataPrompt=Vil du også fjerne alle brukerinnstillinger, hurtigfraser, Telegram-økten og nedlastede lokale TTS-modeller (%APPDATA%\SilentVoice)?

pl.DesktopIconDesc=Utwórz skrót na pulpicie
pl.AutostartDesc=Uruchamiaj {#AppName} automatycznie wraz z systemem Windows (zminimalizowany w zasobniku)
pl.LaunchApp=Uruchom {#AppName}
pl.RemoveUserDataPrompt=Czy usunąć także wszystkie ustawienia użytkownika, szybkie frazy, sesję Telegram oraz pobrane lokalne modele TTS (%APPDATA%\SilentVoice)?

pt.DesktopIconDesc=Criar um atalho no ambiente de trabalho
pt.AutostartDesc=Iniciar o {#AppName} automaticamente com o Windows (minimizado na área de notificação)
pt.LaunchApp=Iniciar o {#AppName}
pt.RemoveUserDataPrompt=Pretende também remover todas as definições do utilizador, frases rápidas, sessão do Telegram e modelos TTS locais transferidos (%APPDATA%\SilentVoice)?

pt_br.DesktopIconDesc=Criar um atalho na área de trabalho
pt_br.AutostartDesc=Iniciar o {#AppName} automaticamente com o Windows (minimizado na bandeja)
pt_br.LaunchApp=Iniciar o {#AppName}
pt_br.RemoveUserDataPrompt=Deseja remover também todas as configurações do usuário, frases rápidas, sessão do Telegram e modelos TTS locais baixados (%APPDATA%\SilentVoice)?

ru.DesktopIconDesc=Создать ярлык на рабочем столе
ru.AutostartDesc=Запускать {#AppName} автоматически вместе с Windows (свёрнутым в трей)
ru.LaunchApp=Запустить {#AppName}
ru.RemoveUserDataPrompt=Удалить также все пользовательские настройки, быстрые фразы, сессию Telegram и скачанные локальные TTS-модели (%APPDATA%\SilentVoice)?

sk.DesktopIconDesc=Vytvoriť zástupcu na pracovnej ploche
sk.AutostartDesc=Spúšťať {#AppName} automaticky so systémom Windows (minimalizované v paneli úloh)
sk.LaunchApp=Spustiť {#AppName}
sk.RemoveUserDataPrompt=Chcete odstrániť aj všetky používateľské nastavenia, rýchle frázy, reláciu Telegram a stiahnuté lokálne modely TTS (%APPDATA%\SilentVoice)?

sl.DesktopIconDesc=Ustvari bližnjico na namizju
sl.AutostartDesc=Samodejno zaženi {#AppName} ob zagonu sistema Windows (pomanjšano v sistemsko vrstico)
sl.LaunchApp=Zaženi {#AppName}
sl.RemoveUserDataPrompt=Ali želite odstraniti tudi vse uporabniške nastavitve, hitre fraze, sejo Telegram in prenesene lokalne modele TTS (%APPDATA%\SilentVoice)?

sv.DesktopIconDesc=Skapa en genväg på skrivbordet
sv.AutostartDesc=Starta {#AppName} automatiskt med Windows (minimerad till systemfältet)
sv.LaunchApp=Starta {#AppName}
sv.RemoveUserDataPrompt=Vill du också ta bort alla användarinställningar, snabbfraser, Telegram-sessionen och nedladdade lokala TTS-modeller (%APPDATA%\SilentVoice)?

ta.DesktopIconDesc=டெஸ்க்டாப்பில் குறுக்குவழியை உருவாக்கு
ta.AutostartDesc=Windows உடன் {#AppName}-ஐ தானாகத் தொடங்கு (டிரேயில் சிறிதாக்கப்பட்டது)
ta.LaunchApp={#AppName}-ஐத் தொடங்கு
ta.RemoveUserDataPrompt=அனைத்து பயனர் அமைப்புகள், விரைவு சொற்றொடர்கள், Telegram அமர்வு மற்றும் பதிவிறக்கப்பட்ட உள்ளூர் TTS மாதிரிகளையும் (%APPDATA%\SilentVoice) அகற்ற விரும்புகிறீர்களா?

th.DesktopIconDesc=สร้างทางลัดบนเดสก์ท็อป
th.AutostartDesc=เปิด {#AppName} อัตโนมัติพร้อม Windows (ย่อไว้ในถาดระบบ)
th.LaunchApp=เปิด {#AppName}
th.RemoveUserDataPrompt=คุณต้องการลบการตั้งค่าผู้ใช้ทั้งหมด วลีด่วน เซสชัน Telegram และโมเดล TTS ที่ดาวน์โหลดไว้ในเครื่อง (%APPDATA%\SilentVoice) ด้วยหรือไม่?

tr.DesktopIconDesc=Masaüstünde kısayol oluştur
tr.AutostartDesc={#AppName} uygulamasını Windows ile otomatik olarak başlat (sistem tepsisine küçültülmüş)
tr.LaunchApp={#AppName} uygulamasını başlat
tr.RemoveUserDataPrompt=Tüm kullanıcı ayarlarını, hızlı ifadeleri, Telegram oturumunu ve indirilen yerel TTS modellerini (%APPDATA%\SilentVoice) de kaldırmak istiyor musunuz?

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIconDesc}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "{cm:AutostartDesc}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\SilentVoice\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; PyInstaller stores the onedir bundle's libraries and data in _internal.
; Replace that directory as a unit so obsolete DLLs/modules cannot remain after
; an update. User settings and downloaded models live under %APPDATA%\SilentVoice.
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"; IconFilename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "SilentVoiceTTS"; ValueData: """{app}\{#AppExeName}"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchApp}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExeName}"; Flags: nowait skipifnotsilent; Check: ShouldAutoRelaunch

[Code]
function OpenEventW(dwDesiredAccess: LongWord; bInheritHandle: Boolean; lpName: String): THandle;
  external 'OpenEventW@kernel32.dll stdcall';
function SetEvent(hEvent: THandle): Boolean;
  external 'SetEvent@kernel32.dll stdcall';
function CloseHandle(hObject: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function ShouldAutoRelaunch(): Boolean;
begin
  Result := (ExpandConstant('{param:AUTORELAUNCH|0}') = '1');
end;

procedure InitializeWizard();
var
  CurDirLower: String;
  LocalAppLower: String;
begin
  CurDirLower := LowerCase(WizardForm.DirEdit.Text);
  LocalAppLower := LowerCase(ExpandConstant('{localappdata}'));
  // Якщо в реєстрі залишився старий шлях у AppData\Local\Programs, перемикаємо на C:\Program Files\SilentVoice
  if (LocalAppLower <> '') and (Pos(LocalAppLower, CurDirLower) > 0) then
  begin
    WizardForm.DirEdit.Text := ExpandConstant('{commonpf}\SilentVoice');
  end;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  Confirm := False;
end;

procedure SignalGracefulQuit();
var
  EvHandle: THandle;
  WaitIdx: Integer;
begin
  if not CheckForMutexes('{#AppMutexName}') then
    Exit;
  EvHandle := OpenEventW($0002, False, 'SilentVoiceTTS_QuitEvent');
  if EvHandle <> 0 then
  begin
    SetEvent(EvHandle);
    CloseHandle(EvHandle);
    for WaitIdx := 1 to 12 do
    begin
      if not CheckForMutexes('{#AppMutexName}') then
        Break;
      Sleep(150);
    end;
  end;
end;

procedure ForceKillProcessByName(const ImageName: String; var KilledAny: Boolean);
var
  Attempt: Integer;
  ResultCode: Integer;
begin
  // Важливо: НЕ використовувати /T для SilentVoice.exe, інакше при запуску
  // автооновлення через ShellExecute("runas") інсталятор може бути в дереві
  // дочірніх процесів SilentVoice.exe і вб'є сам себе.
  for Attempt := 1 to 10 do
  begin
    if Exec('taskkill.exe', '/F /IM ' + ImageName, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0) then
    begin
      KilledAny := True;
      Sleep(200);
    end
    else
      Break;
  end;
end;

procedure CloseRunningApp();
var
  WaitIdx: Integer;
  WasRunning: Boolean;
  KilledAny: Boolean;
begin
  WasRunning := CheckForMutexes('{#AppMutexName}');
  if WasRunning then
    SignalGracefulQuit();

  // Старі версії (зокрема v1.0.3) закривають м'ютекс на початку force_quit_app(),
  // але сам процес ще може висіти при вивантаженні локальних моделей.
  // Тому завжди примусово завершуємо процес за ім'ям без опори лише на м'ютекс.
  KilledAny := False;
  ForceKillProcessByName('{#AppExeName}', KilledAny);
  ForceKillProcessByName('llama-server.exe', KilledAny);
  ForceKillProcessByName('llama-tts.exe', KilledAny);
  ForceKillProcessByName('tts-server.exe', KilledAny);
  ForceKillProcessByName('whisper-cli.exe', KilledAny);

  if CheckForMutexes('{#AppMutexName}') then
  begin
    for WaitIdx := 1 to 10 do
    begin
      if not CheckForMutexes('{#AppMutexName}') then
        Break;
      Sleep(250);
    end;
  end;

  if WasRunning or KilledAny then
  begin
    // Пауза, щоб Windows повністю звільнила файли й DLL перед [InstallDelete]
    Sleep(600);
  end;
end;

function InitializeSetup(): Boolean;
begin
  // Автоматично закриваємо запущену програму ще до перевірки AppMutex інсталятором
  CloseRunningApp();
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  CloseRunningApp();
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  CloseRunningApp();
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  AppDir: String;
  UserDataDir: String;
  PurgeParam: String;
  ShouldPurge: Boolean;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    // Завжди прибираємо запис автозапуску (навіть якщо його увімкнули всередині програми)
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'SilentVoiceTTS');

    // Додатково очищуємо папку програми {app}, якщо окремі DLL були ще заблоковані в момент основного кроку
    AppDir := ExpandConstant('{app}');
    if DirExists(AppDir) then
    begin
      Sleep(400);
      DelTree(AppDir, True, True, True);
    end;

    UserDataDir := ExpandConstant('{userappdata}\SilentVoice');
    if DirExists(UserDataDir) then
    begin
      PurgeParam := ExpandConstant('{param:PURGE|0}');
      ShouldPurge := (PurgeParam = '1');
      if (not ShouldPurge) and (not UninstallSilent) then
      begin
        ShouldPurge := (MsgBox(CustomMessage('RemoveUserDataPrompt'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES);
      end;
      if ShouldPurge then
      begin
        DelTree(UserDataDir, True, True, True);
      end;
    end;
  end;
end;
