"""Test doubles and fixtures."""
import sqlite3


def make_fixture_db(path: str) -> None:
    c = sqlite3.connect(path)
    c.executescript("""
    create table comics (ComicID text, ComicName text, ComicYear text, ComicPublisher text, Have int, Total int);
    create table issues (IssueID text, ComicID text, ComicName text, Issue_Number text, Int_IssueNumber int,
                         Status text, Location text, IssueDate text, ReleaseDate text);
    create table annuals (IssueID text, ComicID text, ComicName text, Issue_Number text, Int_IssueNumber int,
                          Status text, Location text, IssueDate text, ReleaseDate text, Deleted int);
    insert into comics values ('A','Series A','2020','Pub A',1,6), ('B','Series B','2019','Pub B',2,2);
    insert into issues values
      ('a1','A','Series A','1',1000,'Downloaded','Series A 001.cbz','2019-12-01','2019-12-01'),
      ('a2','A','Series A','2',2000,'Wanted',null,'2020-01-01','2020-01-01'),
      ('a3','A','Series A','3',3000,'Skipped','','2020-02-01',''),
      ('a4','A','Series A','4',4000,'Wanted',null,'2999-01-01','2999-01-01'),
      ('a5','A','Series A','5',5000,'Archived',null,'',''),
      ('a6','A','Series A','6',6000,'Skipped',null,'0000-00-00','0000-00-00'),
      ('b1','B','Series B','1',1000,'Downloaded','b1.cbz','2019-01-01',''),
      ('b2','B','Series B','2',2000,'Downloaded','b2.cbz','2019-02-01','');
    insert into annuals values
      ('aa1','A','Series A Annual','1',1000,'Wanted',null,'2020-06-01','',0),
      ('aa2','A','Series A Annual','2',2000,'Wanted',null,'2020-07-01','',1);
    """)
    c.commit()
    c.close()
