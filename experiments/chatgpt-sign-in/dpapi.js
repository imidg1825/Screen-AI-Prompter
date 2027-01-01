import { spawnSync } from "node:child_process";

const PROVIDER_ID = "windows-dpapi-current-user-v1";

function runDpapi(mode, payload) {
  const script = [
    "Add-Type -AssemblyName System.Security",
    "$raw = [Console]::In.ReadToEnd().Trim()",
    "$bytes = [Convert]::FromBase64String($raw)",
    `$out = [System.Security.Cryptography.ProtectedData]::${mode}($bytes, $null, [System.Security.Cryptography.DataProtectionScope]::CurrentUser)`,
    "[Convert]::ToBase64String($out)",
  ].join("; ");

  const result = spawnSync(
    "powershell.exe",
    ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
    {
      input: Buffer.from(payload).toString("base64"),
      encoding: "utf8",
      windowsHide: true,
      timeout: 15000,
    },
  );

  if (result.error || result.status !== 0) {
    throw new Error("DPAPI текущего пользователя недоступен.");
  }

  const encoded = String(result.stdout || "").trim();
  if (!encoded) throw new Error("DPAPI вернул пустой результат.");
  return Buffer.from(encoded, "base64");
}

export function createWindowsDpapiEncryption() {
  const isAvailable = () => {
    if (process.platform !== "win32") return false;
    try {
      const probe = Buffer.from("siwc-stand-dpapi-probe", "utf8");
      const encrypted = runDpapi("Protect", probe);
      const decrypted = runDpapi("Unprotect", encrypted);
      return decrypted.equals(probe);
    } catch {
      return false;
    }
  };

  const requireAvailable = () => {
    if (!isAvailable()) {
      throw new Error("Шифрование DPAPI текущего пользователя недоступно.");
    }
  };

  return {
    id: PROVIDER_ID,
    isAvailable,
    encrypt(plaintext) {
      requireAvailable();
      return runDpapi("Protect", Buffer.from(plaintext, "utf8"));
    },
    decrypt(ciphertext) {
      requireAvailable();
      return runDpapi("Unprotect", Buffer.from(ciphertext)).toString("utf8");
    },
  };
}
