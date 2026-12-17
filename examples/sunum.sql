-- Her sorgunun içindeyken Shift+F5 ile tek tek çalıştırın.
SELECT COUNT(*) AS KitapSayisi FROM books;

SELECT b.title AS Kitap, a.name AS Yazar, b.year AS Yil
FROM books AS b
JOIN authors AS a ON a.id = b.author_id
WHERE a.name = 'Orhan Pamuk'
ORDER BY b.year;

SELECT substr(month, 6, 2) AS Ay, round(revenue, 2) AS Gelir
FROM sales_by_month
ORDER BY month;
