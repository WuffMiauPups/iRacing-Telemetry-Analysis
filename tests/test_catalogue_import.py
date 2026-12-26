"""The Data Center imports in a process of its own, and leaves files alone that are being written."""
import ctypes
import itertools
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEventLoop, QProcess, QTimer

from telemetry import garage
from telemetry.tick_source import in_front

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget
from gui.analyze_tab import AnalyzeTab
from gui.garage_tab import GarageTab

app = QApplication.instance() or QApplication([])


@pytest.fixture
def folder(tmp_path):
    (tmp_path/"telemetry").mkdir()
    (tmp_path/"setups"/"ferrari").mkdir(parents=True)
    return tmp_path


@pytest.fixture
def tab(folder,monkeypatch):
    monkeypatch.chdir(folder)
    tab = GarageTab(Path("logs"),Path("catalogue.sqlite3"),Path("."),auto=False)
    yield tab
    tab.shutdown()


def wait(done, seconds=30):
    end = time.monotonic()+seconds
    while not done():
        assert time.monotonic()<end
        loop = QEventLoop()
        QTimer.singleShot(5,loop.quit)
        loop.exec()


def priority(pid):
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    process = ctypes.c_void_p(kernel.OpenProcess(0x1000,False,pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        return kernel.GetPriorityClass(process)
    finally:
        kernel.CloseHandle(process)


def rows(tab):
    return [tuple(r) for r in tab.db.execute("SELECT path,kind,error FROM files ORDER BY path")]


def test_import_runs_outside_the_app(folder,tab):
    setup = folder/"setups"/"ferrari"/"a.sto"
    setup.write_bytes(b"test")
    tab.start()
    wait(tab.worker.processId)
    assert tab.worker.processId()!=os.getpid() and not tab.rescan.isEnabled()
    wait(lambda: tab.worker is None)
    assert rows(tab)==[(str(setup),"STO","")]
    assert [r["path"] for r in tab.records]==[str(setup)] and tab.rescan.isEnabled()
    assert "1 Setups" in tab.status.text()


def test_reason_of_a_failed_import_is_shown(folder,tab):
    (folder/"telemetry").rmdir()
    tab.start()
    wait(lambda: tab.worker is None)
    assert tab.status.text()==f"Ordner fehlt: {folder/'telemetry'}" and tab.rescan.isEnabled()


def test_a_process_is_started_only_if_there_is_something_new(folder,tab,monkeypatch):
    def looks():
        tab.watch.timeout.emit()
        started = tab.worker is not None
        wait(lambda: tab.worker is None)
        return started

    def write(path,text,age):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(text)
        os.utime(path,(time.time()-age,)*2)

    # Nothing the import takes: the wrong folder, too deep, another name.
    for name in ("telemetry/a.sto","setups/ferrari/a.ibt","logs/old/drive/telemetry_detailed.csv","logs/drive/lap_summary.csv"):
        write(folder/name,"1",60)
    assert not looks()
    setup,drive,own = (folder/name for name in ("setups/ferrari/Q/A.STO","telemetry/a.ibt","logs/drive/telemetry_detailed.csv"))
    write(setup,"1",60)
    assert looks() and not looks()
    write(drive,"1",0)  # being written
    write(own,"1",0)
    assert not looks()
    write(drive,"1",60)  # done; that it cannot be read is no reason to try again and again
    assert looks() and not looks()
    write(own,"1",60)
    assert looks() and not looks()
    write(setup,"2",50)
    assert looks() and not looks()
    shutil.rmtree(folder/"setups")
    assert looks() and not looks()
    assert [kind for _,kind,_ in rows(tab)]==["CSV","IBT"]
    write(drive,"22",0)  # done just now, so the import leaves it for the next one
    tab.start()
    wait(lambda: tab.worker is None)
    monkeypatch.setattr(garage,"WRITING",0)
    assert looks()


def test_a_file_that_goes_while_the_app_looks_is_something_new(folder,monkeypatch):
    drive = folder/"telemetry"/"a.ibt"
    drive.write_bytes(b"1")

    def gone(path):
        assert path==str(drive)
        raise FileNotFoundError

    monkeypatch.setattr(garage,"under_way",gone)
    assert garage.outdated({},folder,folder/"logs") is True


def test_a_failed_import_is_tried_again(folder,tab):
    (folder/"setups"/"ferrari"/"a.sto").write_bytes(b"1")
    os.utime(folder/"setups"/"ferrari"/"a.sto",(0,0))
    (folder/"telemetry").rmdir()
    for _ in range(2):
        tab.look()
        assert tab.worker is not None
        wait(lambda: tab.worker is None)


def test_import_that_does_not_start_gives_a_reason(tab,monkeypatch):
    monkeypatch.setattr(sys,"executable",str(tab.root/"missing.exe"))
    tab.start()
    wait(lambda: tab.worker is None)
    assert tab.status.text() and "Import" not in tab.status.text() and tab.rescan.isEnabled()


def test_lists_nobody_sees_wait_until_their_tab_is_opened(folder):
    tab = GarageTab(folder/"logs",folder/"catalogue.sqlite3",folder,auto=False)
    analyze = AnalyzeTab(str(folder/"logs"))
    analyze.bind_catalogue(tab)
    window = QTabWidget()
    for page in (QWidget(),analyze,tab):
        window.addTab(page,"")
    told = []
    tab.reloaded.connect(lambda: told.append(len(tab.records)))  # the start page of the live tab

    def drive(name):
        tab.db.execute("INSERT INTO files VALUES (?,'v','IBT','','car','spa','Race','',90,2,3,'{}','')",(name,))
        tab.db.commit()
        tab.reload()
        return tab.list.rowCount(),analyze.ibt.list.count()

    assert drive("0.ibt")==(1,1)  # before there is a window
    window.show()
    told.clear()
    assert drive("a.ibt")==(1,1) and told==[2]
    window.setCurrentWidget(analyze)
    assert drive("b.ibt")==(1,3)
    window.setCurrentWidget(tab)
    assert tab.list.rowCount()==3 and drive("c.ibt")==(4,3)
    window.setCurrentWidget(analyze)
    assert analyze.ibt.list.count()==4 and drive("d.ibt")==(4,5)
    tab.open_recording("d.ibt")  # from the start page
    assert tab.showing[tab.list.currentRow()]["path"]=="d.ibt"
    tab.count.setText("as it was")
    window.setCurrentWidget(tab)
    assert tab.count.text()=="as it was"  # nothing new, so it is not built again
    window.close()
    tab.shutdown()


def test_closing_ends_the_import(folder):
    for n in range(400):
        (folder/"setups"/"ferrari"/f"{n}.sto").write_bytes(b"%d"%n)
    tab = GarageTab(folder/"logs",folder/"catalogue.sqlite3",folder,auto=False)
    ended = []
    tab.start()
    process,kill = tab.worker,tab.worker.kill
    process.finished.connect(lambda *_: ended.append(True))
    # On a busy PC it would take seconds to end with its low priority.
    process.kill = lambda: (ended.append(priority(process.processId())),kill())
    wait(lambda: rows(tab))
    db = garage.connect(folder/"catalogue.sqlite3")
    db.execute("BEGIN IMMEDIATE")  # it would wait 10 s for that now
    begin = time.monotonic()
    assert priority(process.processId())==subprocess.BELOW_NORMAL_PRIORITY_CLASS
    tab.shutdown()
    assert ended==[subprocess.NORMAL_PRIORITY_CLASS,True] and time.monotonic()-begin<1
    db.close()
    garage.scan(folder/"catalogue.sqlite3",folder,folder/"logs")  # the next one gets the rest
    db = garage.connect(folder/"catalogue.sqlite3")
    assert db.execute("SELECT count(*) FROM files WHERE error=''").fetchone()[0]==400
    db.close()


def test_the_sim_and_the_live_view_come_first(tab):
    tab.start()  # from the first moment, not only once it has loaded everything
    assert priority(tab.worker.processId())==subprocess.BELOW_NORMAL_PRIORITY_CLASS
    wait(lambda: tab.worker is None)


def test_the_window_comes_first_while_it_keeps_the_interpreter(folder,tab,monkeypatch):
    def level():
        return ctypes.windll.kernel32.GetThreadPriority(ctypes.c_void_p(-2))

    class Process(QProcess):
        def start(self,*args):
            seen.append(("start",level()))
            super().start(*args)

    changed = tab.changed
    seen = []
    monkeypatch.setattr("gui.garage_tab.QProcess",Process)
    monkeypatch.setattr(tab,"changed",lambda: seen.append(("changed",level())) or changed())
    tab.reloaded.connect(lambda: seen.append(("reload",level())))
    for name in "ab":
        (folder/"setups"/"ferrari"/f"{name}.sto").write_text(name)
        tab.start()
        assert level()==0
        wait(lambda: tab.worker is None)
        assert level()==0
    assert seen==[("start",2),("reload",2),("start",2),("changed",2),("reload",2)]
    with pytest.raises(ValueError):
        with in_front():
            raise ValueError
    assert level()==0


def test_progress_is_told_twice_a_second(folder,monkeypatch):
    for n in range(40):
        (folder/"setups"/"ferrari"/f"{n}.sto").write_bytes(b"%d"%n)
    clock = itertools.count(0,.1)  # every look at it takes a tenth of a second
    monkeypatch.setattr(garage,"time",SimpleNamespace(monotonic=lambda: next(clock),time=time.time))
    told = []
    garage.scan(folder/"c.sqlite3",folder,folder/"logs",lambda *a: told.append(a))
    assert told[-1]==(40,40) and 6<=len(told)<=10 and sorted(told)==told


def test_progress_is_shown(tab):
    parts = iter([b"110/400\r\n12",b"0/400\r\n"])
    tab.worker,tab.output = SimpleNamespace(readAll=lambda: next(parts)),""
    tab.progress()
    tab.progress()
    tab.worker = None
    assert tab.status.text().split()==["Import","120","/","400"]


@pytest.mark.parametrize("age,read",[(0,False),(garage.WRITING-1,False),(garage.WRITING+1,True),(-3600,True)])
def test_file_being_written_is_left_for_the_next_time(folder,monkeypatch,age,read):
    seen = []
    monkeypatch.setattr(garage,"describe",lambda path,kind: seen.append(path) or ("","","","","",None,0,0,{}))
    path = folder/"telemetry"/"a.ibt"
    path.touch()
    os.utime(path,(time.time()-age,)*2)
    garage.scan(folder/"c.sqlite3",folder,folder/"logs")
    db = garage.connect(folder/"c.sqlite3")
    assert (seen==[path])==read==bool(db.execute("SELECT count(*) FROM files").fetchone()[0])
    db.close()
