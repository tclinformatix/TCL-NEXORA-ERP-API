import sys,os
import pymysql, psycopg2,pyodbc
from dotenv import load_dotenv

load_dotenv()

class PostGresSQl:

    def get_new_db_connection(self):
        """
        Connect to Django database (PostgreSQL or MySQL)
        
        Args:
            db_type: 'postgresql' or 'mysql'
            host: Database host
            port: Database port
            database: Database name
            username: Database username
            password: Database password
        """
        db_type = os.environ.get('new_db_type')
        host = os.environ.get('new_host')
        port = int(os.environ.get('new_port'))
        database = os.environ.get('new_postgres_database')
        username = os.environ.get('new_user')
        password = os.environ.get('password')
        
        if db_type.lower() == 'postgresql':
            return psycopg2.connect(
                host=host,
                port=port,
                database=database,
                user=username,
                password=password
            )
        elif db_type.lower() == 'mysql':
            return pymysql.connect(
                host=host,
                port=port,
                database=database,
                user=username,
                password=password
            )
        else:
            raise ValueError(f"Unsupported database type: {db_type}")

class MSSM:
    def get_old_db_connection(self):
        """Connect to old SQL Server database"""
        server = os.environ.get('old_database_server')
        database = os.environ.get('old_database_name')
        conn_str = (
            "Driver={ODBC Driver 17 for SQL Server};"
            f"Server={server};"
            f"Database={database};"
            "Trusted_Connection=Yes;"
        )
        return pyodbc.connect(conn_str)