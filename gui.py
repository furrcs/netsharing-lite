import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import asyncio, threading, logging
from pathlib import Path
from datetime import datetime
from transfer import FileTransfer, ConnectionError, ChecksumError, TimeoutError, TransferError
from integrity import IntegrityChecker

logger = logging.getLogger("gui")

class FileTransferGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Сетевой файловый обмен")
        self.root.geometry("800x550")
        
        self.t = FileTransfer("http://localhost:8080")
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=lambda: (asyncio.set_event_loop(self.loop), self.loop.run_forever()), daemon=True).start()
        
        self._ui()
        self.root.after(500, lambda: self._run(self._init()))
        self.root.after(10000, self._check_conn)
    
    def _run(self, c): 
        return asyncio.run_coroutine_threadsafe(c, self.loop)
    
    def _err(self, msg): 
        self.root.after(0, lambda: messagebox.showerror("Ошибка", msg))
    
    def _fmt(self, b): 
        for u in ['Б','КБ','МБ','ГБ']:
            if b < 1024: return f"{b:.1f} {u}"
            b /= 1024
        return f"{b:.1f} ТБ"
    
    def _ui(self):
        # Верхняя панель
        top = ttk.Frame(self.root)
        top.pack(fill=tk.X, padx=10, pady=5)
        self.conn_lbl = ttk.Label(top, text="🟡 Проверка...", font=('Arial', 11, 'bold'))
        self.conn_lbl.pack(side=tk.LEFT)
        self.conn_info = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.conn_info, font=('Arial', 9)).pack(side=tk.LEFT, padx=10)
        ttk.Button(top, text="Обновить", command=lambda: self._run(self._list())).pack(side=tk.RIGHT)
        
        # Вкладки
        nb = ttk.Notebook(self.root)
        nb.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # Вкладка отправки
        up = ttk.Frame(nb)
        nb.add(up, text="📤 Отправка")
        self.upload_path = tk.StringVar()
        ttk.Entry(up, textvariable=self.upload_path, state="readonly").pack(fill=tk.X, padx=10, pady=5)
        ttk.Button(up, text="Обзор", command=lambda: self._browse(self.upload_path, True)).pack(pady=2)
        self.up_info = tk.StringVar(value="Файл не выбран")
        ttk.Label(up, textvariable=self.up_info).pack()
        self.up_bar = ttk.Progressbar(up, length=400)
        self.up_bar.pack(fill=tk.X, padx=10, pady=5)
        self.up_status = tk.StringVar(value="0 / 0")
        ttk.Label(up, textvariable=self.up_status).pack()
        ttk.Button(up, text="Отправить", command=self._upload).pack(pady=10)
        
        # Вкладка получения
        dl = ttk.Frame(nb)
        nb.add(dl, text="📥 Получение")
        cols = ("name", "size", "checksum")
        self.tree = ttk.Treeview(dl, columns=cols, show="headings", height=8)
        for c, w in zip(cols, [300, 80, 200]):
            self.tree.heading(c, text=c); self.tree.column(c, width=w)
        self.tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        self.dl_bar = ttk.Progressbar(dl, length=400)
        self.dl_bar.pack(fill=tk.X, padx=10, pady=5)
        self.dl_status = tk.StringVar(value="0 / 0")
        ttk.Label(dl, textvariable=self.dl_status).pack()
        btn = ttk.Frame(dl)
        btn.pack(pady=5)
        ttk.Button(btn, text="Скачать", command=self._download).pack(side=tk.LEFT, padx=3)
        ttk.Button(btn, text="Удалить", command=lambda: self._run(self._delete())).pack(side=tk.LEFT, padx=3)
        
        # Статус
        self.status = tk.StringVar(value="Готов")
        ttk.Label(self.root, textvariable=self.status, relief=tk.SUNKEN).pack(fill=tk.X, side=tk.BOTTOM)
    
    def _browse(self, var, is_upload=False):
        f = filedialog.askopenfilename() if is_upload else filedialog.asksaveasfilename()
        if f:
            var.set(f)
            if is_upload:
                p = Path(f)
                try:
                    cs = IntegrityChecker.compute_checksum(str(p))[:32]
                except: cs = "?"
                self.up_info.set(f"{p.name}\n{self._fmt(p.stat().st_size)}\nSHA256: {cs}...")
    
    def _upload(self):
        p = self.upload_path.get()
        if not p: return messagebox.showwarning("!", "Выберите файл")
        
        async def up():
            try:
                def prog(c, t):
                    self.root.after(0, lambda: self.up_bar.configure(value=c/t*100 if t else 0))
                    self.root.after(0, lambda: self.up_status.set(f"{self._fmt(c)} / {self._fmt(t)}"))
                
                r = await self.t.upload(p, prog)
                self.root.after(0, lambda: messagebox.showinfo("✓", f"Загружено!\nSHA256: {r['checksum'][:32]}..."))
                await self._list()
            except ConnectionError as e: self._err(f"Нет соединения: {e}")
            except TimeoutError as e: self._err(f"Таймаут: {e}")
            except ChecksumError as e: self._err(f"Ошибка целостности: {e}")
            except Exception as e: self._err(str(e))
        self._run(up())
    
    def _download(self):
        sel = self.tree.selection()
        if not sel: return messagebox.showwarning("!", "Выберите файл")
        name = self.tree.item(sel[0])['values'][0]
        path = filedialog.asksaveasfilename(initialfile=name)
        if not path: return
        
        async def dl():
            try:
                def prog(c, t):
                    self.root.after(0, lambda: self.dl_bar.configure(value=c/t*100 if t else 0))
                    self.root.after(0, lambda: self.dl_status.set(f"{self._fmt(c)} / {self._fmt(t)}"))
                
                ok = await self.t.download(name, path, prog)
                if ok:
                    cs = IntegrityChecker.compute_checksum(path)[:32]
                    self.root.after(0, lambda: messagebox.showinfo("✓", f"Скачано!\nSHA256: {cs}..."))
                else:
                    self._err("Ошибка проверки целостности")
            except ConnectionError as e: self._err(f"Нет соединения: {e}")
            except TimeoutError as e: self._err(f"Таймаут: {e}")
            except ChecksumError as e: self._err(f"Ошибка целостности: {e}")
            except Exception as e: self._err(str(e))
        self._run(dl())
    
    async def _list(self):
        try:
            files = await self.t.list_files()
            def update():
                self.tree.delete(*self.tree.get_children())
                for f in files:
                    cs = f.get('checksum', '?')
                    self.tree.insert("", tk.END, values=(f['name'], self._fmt(f['size']), cs[:32] if cs else '?'))
            self.root.after(0, update)
        except Exception: pass
    
    async def _delete(self):
        sel = self.tree.selection()
        if not sel: return
        name = self.tree.item(sel[0])['values'][0]
        if messagebox.askyesno("?", f"Удалить {name}?"):
            await self.t.delete(name)
            await self._list()
    
    async def _init(self):
        try:
            await self._list()
            h = await self.t.health()
            self.root.after(0, lambda: self.conn_lbl.configure(text="🟢 Подключено", foreground="green"))
            self.root.after(0, lambda: self.conn_info.set(f"{h['storage_size_mb']} МБ, {h['files_count']} файлов"))
        except:
            self.root.after(0, lambda: self.conn_lbl.configure(text="🔴 Отключено", foreground="red"))
    
    def _check_conn(self):
        self._run(self._init())
        self.root.after(10000, self._check_conn)

def main():
    logging.basicConfig(level=logging.INFO)
    root = tk.Tk()
    app = FileTransferGUI(root)
    root.mainloop()

if __name__ == "__main__":
    main()