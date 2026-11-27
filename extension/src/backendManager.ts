/**
 * Manajer proses Python Backend (Start / Stop Server + Output Channel logging).
 * Menjalankan `backend/server.py` melalui `child_process.spawn` tanpa shell,
 * otomatis mendeteksi virtual environment `.venv` jika tersedia.
 */

import { ChildProcess, spawn } from 'child_process';
import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';
import { ApiClient } from './apiClient';

export type ServerState = 'running' | 'starting' | 'stopped';

export class BackendManager {
  private proc: ChildProcess | null = null;
  private state: ServerState = 'stopped';
  private readonly onStateChangedEmitter = new vscode.EventEmitter<ServerState>();
  public readonly onStateChanged = this.onStateChangedEmitter.event;

  constructor(
    private readonly extensionPath: string,
    private readonly outputChannel: vscode.OutputChannel,
    private readonly apiClient: ApiClient
  ) {}

  public getState(): ServerState {
    return this.state;
  }

  private setState(next: ServerState): void {
    if (this.state !== next) {
      this.state = next;
      this.onStateChangedEmitter.fire(next);
    }
  }

  /**
   * Mendeteksi lokasi folder `backend/` yang berisi `server.py`.
   */
  private resolveBackendDir(): string | null {
    const config = vscode.workspace.getConfiguration('universalAssistant');
    const configuredDir = config.get<string>('backendDir', '').trim();
    const candidates: string[] = [];

    if (configuredDir) {
      candidates.push(configuredDir);
    }

    // Relatif terhadap folder extension (mis. universal-local-assistant/extension -> ../backend)
    candidates.push(path.resolve(this.extensionPath, '..', 'backend'));

    // Cek folder workspace yang sedang dibuka di VS Code
    for (const folder of vscode.workspace.workspaceFolders || []) {
      const ws = folder.uri.fsPath;
      candidates.push(path.join(ws, 'backend'));
      candidates.push(path.join(ws, 'universal-local-assistant', 'backend'));
    }

    for (const dir of candidates) {
      if (fs.existsSync(path.join(dir, 'server.py'))) {
        return dir;
      }
    }
    return null;
  }

  /**
   * Menentukan interpreter Python (prioritaskan `.venv` lokal di dalam folder backend).
   */
  private resolvePythonInterpreter(backendDir: string): string {
    const config = vscode.workspace.getConfiguration('universalAssistant');
    const configuredPython = config.get<string>('pythonPath', 'python3').trim();

    if (configuredPython && configuredPython !== 'python3' && configuredPython !== 'python') {
      return configuredPython;
    }

    const venvUnix = path.join(backendDir, '.venv', 'bin', 'python');
    const venvWin = path.join(backendDir, '.venv', 'Scripts', 'python.exe');
    if (fs.existsSync(venvUnix)) {
      return venvUnix;
    }
    if (fs.existsSync(venvWin)) {
      return venvWin;
    }
    return configuredPython || (process.platform === 'win32' ? 'python' : 'python3');
  }

  /**
   * Memeriksa apakah server backend sudah aktif (baik dimulai extension maupun manual).
   */
  public async refreshHealth(): Promise<boolean> {
    try {
      await this.apiClient.health();
      this.setState('running');
      return true;
    } catch {
      if (!this.proc) {
        this.setState('stopped');
      }
      return false;
    }
  }

  /**
   * Menjalankan proses Python backend secara lokal.
   */
  public async startServer(): Promise<boolean> {
    if (await this.refreshHealth()) {
      this.outputChannel.appendLine('[INFO] Backend sudah berjalan di localhost.');
      vscode.window.showInformationMessage('Backend Universal Assistant sudah aktif.');
      return true;
    }

    const backendDir = this.resolveBackendDir();
    if (!backendDir) {
      const msg =
        'Folder backend/ (berisi server.py) tidak ditemukan. Atur setting "universalAssistant.backendDir".';
      this.outputChannel.appendLine(`[ERROR] ${msg}`);
      vscode.window.showErrorMessage(msg);
      return false;
    }

    const pythonBin = this.resolvePythonInterpreter(backendDir);
    const serverScript = path.join(backendDir, 'server.py');

    this.outputChannel.show(true);
    this.outputChannel.appendLine(`[INFO] Menjalankan backend: ${pythonBin} "${serverScript}"`);
    this.setState('starting');

    const backendUrl = vscode.workspace
      .getConfiguration('universalAssistant')
      .get<string>('backendUrl', 'http://127.0.0.1:5000');
    let host = '127.0.0.1';
    let port = '5000';
    try {
      const parsed = new URL(backendUrl);
      host = parsed.hostname || '127.0.0.1';
      port = parsed.port || '5000';
    } catch {
      // Gunakan default 127.0.0.1:5000 jika URL tidak valid
    }

    try {
      const sessionToken = crypto.randomBytes(24).toString('hex');
      this.apiClient.setAuthToken(sessionToken);
      this.proc = spawn(pythonBin, [serverScript], {
        cwd: backendDir,
        env: {
          ...process.env,
          PYTHONUNBUFFERED: '1',
          ULA_HOST: host,
          ULA_PORT: port,
          ULA_API_TOKEN: sessionToken,
        },
        shell: false,
      });

      this.proc.stdout?.on('data', (chunk: Buffer) => {
        this.outputChannel.append(chunk.toString('utf-8'));
      });

      this.proc.stderr?.on('data', (chunk: Buffer) => {
        this.outputChannel.append(chunk.toString('utf-8'));
      });

      this.proc.on('error', (err: Error) => {
        this.outputChannel.appendLine(`[ERROR] Gagal menjalankan Python backend: ${err.message}`);
        this.proc = null;
        this.apiClient.setAuthToken(null);
        this.setState('stopped');
      });

      this.proc.on('exit', (code, signal) => {
        this.outputChannel.appendLine(
          `[INFO] Proses backend berhenti (code=${code ?? 'null'}, signal=${signal ?? 'null'}).`
        );
        this.proc = null;
        this.apiClient.setAuthToken(null);
        this.setState('stopped');
      });

      // Tunggu hingga /health merespons OK (maksimal 12 detik)
      const deadline = Date.now() + 12000;
      while (Date.now() < deadline) {
        if (!this.proc) {
          break;
        }
        try {
          await this.apiClient.health();
          this.setState('running');
          this.outputChannel.appendLine('[INFO] Backend berhasil aktif dan siap melayani permintaan.');
          vscode.window.showInformationMessage('Backend Universal Assistant berhasil dijalankan.');
          return true;
        } catch {
          await new Promise((resolve) => setTimeout(resolve, 400));
        }
      }

      this.outputChannel.appendLine(
        '[WARN] Backend belum merespons /health dalam 12 detik. Periksa dependensi di requirements.txt.'
      );
      vscode.window.showWarningMessage(
        'Backend gagal merespons dalam 12 detik. Cek Output Channel "Universal Assistant".'
      );
      this.stopServer();
      return false;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      this.outputChannel.appendLine(`[ERROR] Exception saat memulai backend: ${msg}`);
      this.setState('stopped');
      return false;
    }
  }

  /**
   * Menghentikan proses Python backend yang dijalankan oleh extension.
   */
  public stopServer(): void {
    if (!this.proc) {
      this.setState('stopped');
      this.outputChannel.appendLine('[INFO] Tidak ada proses backend yang dikelola extension.');
      return;
    }

    const target = this.proc;
    this.outputChannel.appendLine('[INFO] Menghentikan backend Universal Assistant...');
    target.kill('SIGTERM');

    setTimeout(() => {
      if (!target.killed) {
        target.kill('SIGKILL');
      }
    }, 2500);

    this.proc = null;
    this.apiClient.setAuthToken(null);
    this.setState('stopped');
    vscode.window.showInformationMessage('Backend Universal Assistant telah dihentikan.');
  }

  public dispose(): void {
    if (this.proc) {
      this.proc.kill('SIGTERM');
      this.proc = null;
    }
    this.onStateChangedEmitter.dispose();
  }
}

