# PC 上で romaji-guard の純粋な C 部分 (デコーダ・送信制御) をテストする。
SRC := ../../src/romaji_guard
CFLAGS := -std=c11 -Wall -Wextra -Werror -O2 -I$(SRC)

.PHONY: test clean
test: test_hmm test_policy
	./test_hmm
	./test_policy

test_hmm: test_hmm.c $(SRC)/rg_hmm.c $(SRC)/rg_model_data.c $(SRC)/rg_dict_data.c
	$(CC) $(CFLAGS) -o $@ $^

test_policy: test_policy.c $(SRC)/rg_policy.c $(SRC)/rg_hmm.c $(SRC)/rg_model_data.c $(SRC)/rg_dict_data.c
	$(CC) $(CFLAGS) -o $@ $^

clean:
	rm -f test_hmm test_policy
